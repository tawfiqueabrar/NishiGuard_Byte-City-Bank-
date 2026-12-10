"""Session manager tests: ordering, duplicates, gap timeout, concurrency."""

from __future__ import annotations

import asyncio
import copy
import random

import pytest

from app import pipeline, session
from app.errors import ApiError
from app.rules import compiler

pytestmark = pytest.mark.asyncio

GAP_MS = 200
TS = "2026-12-10T23:00:00+06:00"


def start_event(sid: str, gap_ms: int = GAP_MS) -> dict:
    return {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_ms,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def ev(sid: str, seq: int, **extra) -> dict:
    base = {
        "session_id": sid,
        "seq": seq,
        "type": "LOGIN",
        "ts": TS,
        "received_at": TS,
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": True,
    }
    base.update(extra)
    return base


class FakePipeline:
    """Records the order of processed seqs and checks there is no overlap per session."""

    def __init__(self, delay: float = 0.002):
        self.order: dict[str, list[int]] = {}
        self.active: dict[str, int] = {}
        self.calls = 0
        self.delay = delay
        self.results: dict[int, tuple[int, dict] | Exception] = {}

    async def process_event(self, state, event):
        sid = state.session_id
        self.active[sid] = self.active.get(sid, 0) + 1
        assert self.active[sid] == 1, "two events of one session processed in parallel"
        try:
            self.calls += 1
            self.order.setdefault(sid, []).append(event["seq"])
            await asyncio.sleep(self.delay * random.random())
            special = self.results.get(event["seq"])
            if isinstance(special, Exception):
                raise special
            if special is not None:
                return special
            return 200, {"decision": "ACK", "seq": event["seq"], "call": self.calls}
        finally:
            self.active[sid] -= 1


@pytest.fixture
def fake(monkeypatch):
    f = FakePipeline()
    monkeypatch.setattr(pipeline, "process_event", f.process_event)
    return f


@pytest.fixture
def mgr():
    return session.SessionManager()


async def started(mgr, sid="S-1", gap_ms=GAP_MS):
    status, body = await mgr.handle(start_event(sid, gap_ms))
    assert status == 200 and body["decision"] == "ACK"
    return sid


async def later(delay, coro):
    await asyncio.sleep(delay)
    return await coro


# ----------------------------------------------------------------------------
# ordering
# ----------------------------------------------------------------------------

async def test_in_order(mgr, fake):
    sid = await started(mgr)
    for seq in (2, 3, 4):
        status, body = await mgr.handle(ev(sid, seq))
        assert status == 200 and body["seq"] == seq
    assert fake.order[sid] == [2, 3, 4]


async def test_out_of_order_wave(mgr, fake):
    sid = await started(mgr)
    await mgr.handle(ev(sid, 2))
    r4, r3 = await asyncio.gather(mgr.handle(ev(sid, 4)), later(0.02, mgr.handle(ev(sid, 3))))
    assert fake.order[sid] == [2, 3, 4]
    assert r3[0] == 200 and r3[1]["seq"] == 3
    assert r4[0] == 200 and r4[1]["seq"] == 4


# ----------------------------------------------------------------------------
# duplicates
# ----------------------------------------------------------------------------

async def test_duplicate_returns_identical_body(mgr, fake):
    sid = await started(mgr)
    first = await mgr.handle(ev(sid, 2))
    again = await mgr.handle(ev(sid, 2))
    assert again == first
    assert fake.calls == 1


async def test_duplicate_survives_rule_change_and_mutation(mgr, fake):
    sid = await started(mgr)
    first = await mgr.handle(ev(sid, 2))
    first[1]["decision"] = "MUTATED"  # the caller's copy must not leak into the store
    await mgr.handle(ev(sid, 3, type="RULES_UPDATE", rules={"version": "R-2"}))
    again = await mgr.handle(ev(sid, 2))
    assert again[1]["decision"] == "ACK" and again[1]["call"] == 1


async def test_changed_payload_is_mismatch(mgr, fake):
    sid = await started(mgr)
    await mgr.handle(ev(sid, 2))
    with pytest.raises(ApiError) as exc:
        await mgr.handle(ev(sid, 2, geo="Chittagong"))
    assert (exc.value.status, exc.value.code) == (409, "PAYLOAD_MISMATCH")


async def test_only_received_at_differs_is_duplicate(mgr, fake):
    sid = await started(mgr)
    first = await mgr.handle(ev(sid, 2))
    again = await mgr.handle(ev(sid, 2, received_at="2026-12-10T23:00:09+06:00"))
    assert again == first and fake.calls == 1


async def test_duplicate_while_buffered_shares_answer(mgr, fake):
    sid = await started(mgr)
    a = asyncio.ensure_future(mgr.handle(ev(sid, 3)))
    b = asyncio.ensure_future(later(0.01, mgr.handle(ev(sid, 3))))
    await asyncio.sleep(0.02)
    with pytest.raises(ApiError) as exc:
        await mgr.handle(ev(sid, 3, geo="Khulna"))  # buffered + different payload
    assert exc.value.code == "PAYLOAD_MISMATCH"
    await mgr.handle(ev(sid, 2))
    ra, rb = await asyncio.gather(a, b)
    assert ra == rb and fake.order[sid] == [2, 3]


async def test_duplicate_session_start(mgr, fake):
    sid = await started(mgr)
    again = await mgr.handle(start_event(sid))
    assert again[0] == 200 and again[1]["decision"] == "ACK"
    changed = start_event(sid)
    changed["config"]["hold_capacity_per_hour"] = 9
    with pytest.raises(ApiError) as exc:
        await mgr.handle(changed)
    assert exc.value.code == "PAYLOAD_MISMATCH"


async def test_concurrent_duplicate_session_start(mgr, fake):
    r1, r2 = await asyncio.gather(mgr.handle(start_event("S-9")), mgr.handle(start_event("S-9")))
    assert r1 == r2
    assert len(mgr.sessions) == 1


# ----------------------------------------------------------------------------
# gap timeout / STALE_SEQ
# ----------------------------------------------------------------------------

async def test_dropped_seq_gives_up_then_stale(mgr, fake):
    sid = await started(mgr)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    r3, r4 = await asyncio.gather(mgr.handle(ev(sid, 3)), mgr.handle(ev(sid, 4)))
    waited = loop.time() - t0
    assert GAP_MS / 1000 * 0.9 <= waited < GAP_MS / 1000 + 0.5
    assert fake.order[sid] == [3, 4]
    assert r3[0] == r4[0] == 200
    with pytest.raises(ApiError) as exc:
        await mgr.handle(ev(sid, 2))
    assert (exc.value.status, exc.value.code) == (409, "STALE_SEQ")
    # answered seqs still dedupe after the give-up
    assert await mgr.handle(ev(sid, 3)) == r3


async def test_second_gap_after_give_up(mgr, fake):
    sid = await started(mgr)
    # 2 and 5 are dropped: 3,4 wait one timeout, then 6 is blocked behind 5.
    results = await asyncio.gather(*(mgr.handle(ev(sid, s)) for s in (3, 4, 6)))
    assert all(r[0] == 200 for r in results)
    assert fake.order[sid] == [3, 4, 6]
    for s in (2, 5):
        with pytest.raises(ApiError) as exc:
            await mgr.handle(ev(sid, s))
        assert exc.value.code == "STALE_SEQ"


async def test_gap_filled_in_time_gives_up_nothing(mgr, fake):
    sid = await started(mgr)
    r = await asyncio.gather(mgr.handle(ev(sid, 3)), later(0.1, mgr.handle(ev(sid, 2))))
    assert fake.order[sid] == [2, 3] and all(x[0] == 200 for x in r)
    assert mgr.sessions[sid].given_up == set()


async def test_invalid_event_does_not_take_turn(mgr, fake):
    sid = await started(mgr)
    bad = ev(sid, 2, type="TRANSFER", account_id="A-404", amount=5)
    with pytest.raises(ApiError) as exc:
        await mgr.handle(bad)
    assert (exc.value.status, exc.value.code) == (400, "UNKNOWN_ACCOUNT")
    status, body = await mgr.handle(ev(sid, 2))
    assert status == 200 and fake.order[sid] == [2]


# ----------------------------------------------------------------------------
# pipeline outcomes
# ----------------------------------------------------------------------------

async def test_422_takes_its_turn_and_is_stored(mgr, fake):
    sid = await started(mgr)
    fake.results[2] = (422, {"error": "COMPILATION_FAILED"})
    assert await mgr.handle(ev(sid, 2, type="RULES_UPDATE", rules={"v": 1})) == (422, {"error": "COMPILATION_FAILED"})
    assert (await mgr.handle(ev(sid, 3)))[0] == 200
    assert await mgr.handle(ev(sid, 2, type="RULES_UPDATE", rules={"v": 1})) == (422, {"error": "COMPILATION_FAILED"})
    assert fake.order[sid] == [2, 3]


async def test_pipeline_exception_gives_500_and_night_moves_on(mgr, fake):
    sid = await started(mgr)
    fake.results[3] = RuntimeError("boom")
    r3, r4 = await asyncio.gather(mgr.handle(ev(sid, 3)), mgr.handle(ev(sid, 4)))
    # 2 was never sent: the gap timer gives it up, then 3 fails and 4 still runs
    assert r3[0] == 500 and r4[0] == 200
    assert fake.order[sid] == [3, 4]


async def test_precompile_called_for_buffered_rules_update(mgr, fake, monkeypatch):
    seen = []
    monkeypatch.setattr(compiler, "precompile", lambda rules: seen.append(rules["version"]))
    sid = await started(mgr)
    task = asyncio.ensure_future(mgr.handle(ev(sid, 3, type="RULES_UPDATE", rules={"version": "R-7"})))
    await asyncio.sleep(0.01)
    assert seen == ["R-7"]  # called while still buffered
    await mgr.handle(ev(sid, 2))
    await task


# ----------------------------------------------------------------------------
# concurrency and isolation
# ----------------------------------------------------------------------------

async def test_rush_hour_30_concurrent(mgr, fake):
    sid = await started(mgr)
    seqs = list(range(2, 32))
    random.shuffle(seqs)

    async def send(s):
        await asyncio.sleep(random.random() * 0.05)
        return s, await mgr.handle(ev(sid, s))

    results = await asyncio.gather(*(send(s) for s in seqs))
    assert fake.order[sid] == list(range(2, 32))
    for s, (status, body) in results:
        assert status == 200 and body["seq"] == s


async def test_two_sessions_interleaved(mgr, fake):
    a = await started(mgr, "S-A")
    b = await started(mgr, "S-B")
    order = [(a, 3), (b, 2), (a, 2), (b, 4), (b, 3), (a, 4)]
    results = await asyncio.gather(*(later(i * 0.005, mgr.handle(ev(s, q))) for i, (s, q) in enumerate(order)))
    assert all(r[0] == 200 for r in results)
    assert fake.order[a] == [2, 3, 4] and fake.order[b] == [2, 3, 4]


async def test_slow_session_does_not_block_another(mgr, fake):
    a = await started(mgr, "S-A")
    b = await started(mgr, "S-B")
    blocked = asyncio.ensure_future(mgr.handle(ev(a, 3)))  # waits on a gap
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await mgr.handle(ev(b, 2))
    assert loop.time() - t0 < 0.1
    await blocked


async def test_unknown_session(mgr, fake):
    with pytest.raises(ApiError) as exc:
        await mgr.handle(ev("S-NOPE", 2))
    assert (exc.value.status, exc.value.code) == (400, "UNKNOWN_SESSION")


async def test_fingerprint_ignores_received_at_and_key_order():
    e = ev("S", 2)
    other = dict(reversed(list(copy.deepcopy(e).items())))
    other["received_at"] = "2026-12-10T23:59:59+06:00"
    assert session.fingerprint(e) == session.fingerprint(other)
