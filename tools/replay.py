#!/usr/bin/env python3
"""Replay a night file against a running Night Watch server and diff it.

Usage:
    python tools/replay.py docs/Night_Watch_Night_0.json [--base http://localhost:8000]
    python tools/replay.py <night.json> --base <url> [--session-suffix X]
    python tools/replay.py <night.json> --base <url> --dup
    python tools/replay.py <night.json> --base <url> --shuffle-window 3

The night file is the Night-0 format: a list of deliveries, each with an
`event`, the expected `status` and the expected `body`.

Deliveries are sent in file order. Consecutive deliveries that share the
wave "ooo" and the same "block" form one wave and are sent CONCURRENTLY,
in the listed order, with a small stagger between them. Everything else is
sent one at a time, waiting for each response.

Comparison: the status must match; for a 200 body the graded fields are
compared (`decision`, `reason_codes`, `matched_rules`, `actions`,
`balance_after`, and each key of the expected `facts` separately); for an
error the error code must match. `explanation` is ignored.

Exit code is 1 if any check fails.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import random
import sys
from pathlib import Path

import httpx

#: The graded fields of a 200 response body.
BODY_FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")

#: Stagger between the deliveries of one out-of-order wave, in seconds.
WAVE_STAGGER = 0.05  # 50 ms, inside the spec's "at most 100 ms"


# --------------------------------------------------------------------------
# comparison
# --------------------------------------------------------------------------

class Result:
    """The outcome of comparing one delivery."""

    def __init__(self, seq: int, event_type: str) -> None:
        self.seq = seq
        self.event_type = event_type
        self.checks = 0
        self.failures: list[str] = []

    @property
    def passed(self) -> bool:
        return not self.failures

    def check(self, name: str, expected, actual) -> None:
        """Compare one graded value."""
        self.checks += 1
        if expected != actual:
            self.failures.append(
                f"{name}: expected {json.dumps(expected, ensure_ascii=False)}, "
                f"got {json.dumps(actual, ensure_ascii=False)}"
            )


def compare(seq: int, event_type: str, expected_status: int, expected_body: dict,
            actual_status: int, actual_body: dict) -> Result:
    """Compare one response against its expected status and body."""
    result = Result(seq, event_type)
    result.check("status", expected_status, actual_status)

    if expected_status == 200:
        for field in BODY_FIELDS:
            if field in expected_body:
                result.check(field, expected_body[field], actual_body.get(field))
        expected_facts = expected_body.get("facts") or {}
        actual_facts = actual_body.get("facts") or {}
        for name, value in expected_facts.items():
            result.check(f"facts.{name}", value, actual_facts.get(name))
    else:
        result.check("error", expected_body.get("error"), actual_body.get("error"))
    return result


# --------------------------------------------------------------------------
# delivery
# --------------------------------------------------------------------------

async def post(client: httpx.AsyncClient, base: str, event: dict) -> tuple[int, dict]:
    """POST one event and return `(status, body)`."""
    response = await client.post(f"{base.rstrip('/')}/decide", json=event)
    try:
        body = response.json()
    except ValueError:
        body = {"error": f"<non-JSON response: {response.text[:120]}>"}
    return response.status_code, body


async def send_sequentially(client: httpx.AsyncClient, base: str, deliveries: list[dict],
                            ) -> list[tuple[int, int, dict]]:
    """Send deliveries one at a time, in order. Returns (seq, status, body)."""
    out = []
    for delivery in deliveries:
        status, body = await post(client, base, delivery["event"])
        out.append((delivery["event"].get("seq"), status, body))
    return out


async def send_wave(client: httpx.AsyncClient, base: str, deliveries: list[dict],
                    ) -> list[tuple[int, int, dict]]:
    """Send one out-of-order wave concurrently, with a small stagger.

    The deliveries are sent in the listed order; each waits a little longer
    than the previous one.
    """
    tasks = []
    for index, delivery in enumerate(deliveries):
        tasks.append(_staggered_post(client, base, delivery["event"], index * WAVE_STAGGER))
    results = await asyncio.gather(*tasks)
    return [(d["event"].get("seq"), status, body)
            for d, (status, body) in zip(deliveries, results)]


async def _staggered_post(client: httpx.AsyncClient, base: str, event: dict,
                           delay: float) -> tuple[int, dict]:
    await asyncio.sleep(delay)
    return await post(client, base, event)


# --------------------------------------------------------------------------
# the replay itself
# --------------------------------------------------------------------------

def group_waves(deliveries: list[dict]) -> list[list[dict]]:
    """Split the deliveries into waves.

    A wave is either one ordinary delivery, or a run of consecutive "ooo"
    deliveries sharing the same "block".
    """
    waves: list[list[dict]] = []
    index = 0
    while index < len(deliveries):
        delivery = deliveries[index]
        if delivery.get("wave") == "ooo":
            block = delivery.get("block")
            run = []
            while (index < len(deliveries)
                   and deliveries[index].get("wave") == "ooo"
                   and deliveries[index].get("block") == block):
                run.append(deliveries[index])
                index += 1
            waves.append(run)
        else:
            waves.append([delivery])
            index += 1
    return waves


async def replay(night: dict, base: str, session_suffix: str | None,
                  dup: bool, shuffle_window: int, seed: int | None) -> tuple[list[Result], int]:
    """Replay a night and return the per-delivery results plus the total checks."""
    deliveries = copy.deepcopy(night.get("deliveries") or [])

    if session_suffix:
        for delivery in deliveries:
            event = delivery.get("event") or {}
            if "session_id" in event:
                event["session_id"] = f"{event['session_id']}{session_suffix}"

    if shuffle_window > 1:
        deliveries = shuffle(deliveries, shuffle_window, seed)

    results: list[Result] = []
    waves = group_waves(deliveries)

    async with httpx.AsyncClient(timeout=30.0) as client:
        for wave in waves:
            if len(wave) == 1:
                status, body = await post(client, base, wave[0]["event"])
                results.append(compare(wave[0]["event"].get("seq"),
                                       wave[0]["event"].get("type", ""),
                                       wave[0].get("status", 200),
                                       wave[0].get("body") or {},
                                       status, body))
                if dup:
                    await _check_duplicate(client, base, wave[0], results)
            else:
                responses = await send_wave(client, base, wave)
                for delivery, (_seq, status, body) in zip(wave, responses):
                    results.append(compare(delivery["event"].get("seq"),
                                           delivery["event"].get("type", ""),
                                           delivery.get("status", 200),
                                           delivery.get("body") or {},
                                           status, body))
                if dup:
                    for delivery, (_seq, status, body) in zip(wave, responses):
                        await _check_duplicate(client, base, delivery, results,
                                               first=(status, body))

    total_checks = sum(r.checks for r in results)
    return results, total_checks


async def _check_duplicate(client: httpx.AsyncClient, base: str, delivery: dict,
                           results: list[Result], first: tuple[int, dict] | None = None) -> None:
    """Send the same event again and check the answer is identical."""
    if first is None:
        status, body = await post(client, base, delivery["event"])
    else:
        status, body = first
    status2, body2 = await post(client, base, delivery["event"])
    result = Result(delivery["event"].get("seq"), f"{delivery['event'].get('type', '')} (dup)")
    result.check("dup status", status, status2)
    for field in BODY_FIELDS:
        if field in body:
            result.check(f"dup {field}", body[field], body2.get(field))
    results.append(result)


def shuffle(deliveries: list[dict], window: int, seed: int | None) -> list[dict]:
    """Randomly reorder the deliveries within windows of `window`.

    The first delivery (the SESSION_START) always stays first; it has to
    arrive before the rest of the night.
    """
    rng = random.Random(seed)
    out = list(deliveries)
    start = 1 if out and out[0].get("event", {}).get("seq") == 1 else 0
    index = start
    while index < len(out):
        chunk = out[index:index + window]
        rng.shuffle(chunk)
        if len(chunk) > 1:
            # Send the window concurrently like the grader's out-of-order
            # waves; sent one by one, the reordered events would wait out
            # the gap timeout and the early ones would turn STALE_SEQ.
            for delivery in chunk:
                delivery["wave"] = "ooo"
                delivery["block"] = f"shuffle-{index}"
        out[index:index + window] = chunk
        index += window
    return out


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------

def report(results: list[Result], total_checks: int) -> None:
    """Print the per-seq PASS/FAIL table and the final score."""
    print(f"{'seq':>4}  {'type':<16} {'result':<6} checks")
    print("-" * 64)
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        print(f"{result.seq:>4}  {result.event_type:<16} {status:<6} {result.checks}")
        for failure in result.failures:
            print(f"        - {failure}")
    passed = sum(r.checks for r in results if r.passed)
    print("-" * 64)
    failed = [r for r in results if not r.passed]
    print(f"checks passed {passed} / {total_checks}")
    if failed:
        print(f"FAILED deliveries: {len(failed)} of {len(results)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay a night against a Night Watch server.")
    parser.add_argument("night", type=Path, help="the night JSON file")
    parser.add_argument("--base", default="http://localhost:8000",
                        help="the server's base URL (default: http://localhost:8000)")
    parser.add_argument("--session-suffix", default=None,
                        help="append this to every session_id, so the same night can be replayed "
                             "(use --session-suffix=-t1 if the suffix starts with a dash)")
    parser.add_argument("--dup", action="store_true",
                        help="send every event twice and check the second answer equals the first")
    parser.add_argument("--shuffle-window", type=int, default=0, metavar="N",
                        help="randomly reorder the events within windows of N (seq 1 stays first)")
    parser.add_argument("--seed", type=int, default=None,
                        help="seed for --shuffle-window, so a run can be reproduced")
    args = parser.parse_args(argv)

    if not args.night.is_file():
        print(f"no such night file: {args.night}", file=sys.stderr)
        return 2

    night = json.loads(args.night.read_text())
    results, total_checks = asyncio.run(
        replay(night, args.base, args.session_suffix, args.dup,
               args.shuffle_window, args.seed)
    )
    report(results, total_checks)
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
