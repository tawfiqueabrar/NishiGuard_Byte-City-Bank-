"""Decision pipeline — Part 3 (C2): ledger, holds, verdicts, freezes.

Follows Problem Statement §10 step by step. Preconditions (guaranteed by
app.session): the event is valid, new, in its seq turn, and its accounts exist.
"""

from __future__ import annotations

import json
from typing import Any

from app import facts
from app.constants import MONEY_IN, MONEY_OUT, ack_body
from app.rules import compiler
from app.rules.evaluator import facts_read, run_rules
from app.rules.types import CompiledRuleset
from app.state import Account, HistEntry, Hold, SessionState
from app.timeutil import hour_bucket, parse_ts

# ----------------------------------------------------------------------------
# session start / rules
# ----------------------------------------------------------------------------

def _default_only(ruleset_json: Any) -> CompiledRuleset:
    """The ruleset's default with no rules: used after a failed SESSION_START (Rule Language §1.8)."""
    rj = ruleset_json if isinstance(ruleset_json, dict) else {}
    default = rj.get("default") if isinstance(rj.get("default"), dict) else {}
    return CompiledRuleset(
        version=str(rj.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=[],
        ok=False,
    )


async def start_session(event: dict) -> tuple[SessionState, int, dict]:
    """SESSION_START -> (state, 200, ACK), also when compilation failed."""
    config = event.get("config") or {}
    accounts = {
        raw["account_id"]: Account(raw["account_id"], raw["customer_id"], raw["balance"])
        for raw in config.get("accounts") or []
    }
    rules_json = config.get("rules") or {}
    ruleset = await compiler.compile_ruleset(rules_json)
    failed = not ruleset.ok
    if failed:
        ruleset = _default_only(rules_json)

    state = SessionState(
        session_id=event.get("session_id", ""),
        config=config,
        accounts=accounts,
        ruleset=ruleset,
    )
    state.history.append(HistEntry(event["seq"], event["type"], parse_ts(event["ts"]), event))
    # Never 422 (RULES.md B.5): the expected answer is always the ACK. After a
    # failed compile the night runs on the ruleset's default only.
    return state, 200, ack_body()


# ----------------------------------------------------------------------------
# every other event
# ----------------------------------------------------------------------------

async def process_event(state: SessionState, event: dict) -> tuple[int, dict]:
    """Process one non-start event and append it to the night's history."""
    dt = parse_ts(event["ts"])
    etype = event["type"]

    if etype == "RULES_UPDATE":
        status, body = await _rules_update(state, event)
    elif etype in MONEY_IN:
        status, body = 200, _money_in(state, event)
    elif etype in MONEY_OUT:
        status, body = 200, _money_out(state, event, dt)
    else:
        if etype == "ANALYST_VERDICT":
            _verdict(state, event)
        status, body = 200, ack_body()

    state.history.append(HistEntry(event["seq"], etype, dt, event))
    return status, body


async def _rules_update(state: SessionState, event: dict) -> tuple[int, dict]:
    new = await compiler.compile_ruleset(event.get("rules") or {})
    if not new.ok:
        return 200, ack_body()  # never 422; the previous ruleset stays in force
    state.ruleset = new
    return 200, ack_body()


def _verdict(state: SessionState, event: dict) -> None:
    """Problem Statement §10.4."""
    ref = event.get("ref_seq")
    verdict = event.get("verdict")

    hold = state.holds.get(ref)
    if hold is not None and hold.is_open:
        if verdict == "FRAUD":
            state.accounts[hold.account_id].available += hold.amount  # released
        elif verdict == "LEGIT":
            # captured: it stays debited; an INTERNAL transfer now credits the receiver
            if hold.rail == "INTERNAL" and hold.cp_account_id in state.accounts:
                state.accounts[hold.cp_account_id].available += hold.amount
        hold.is_open = False

    if verdict == "FRAUD":
        for entry in state.history:
            if entry.seq == ref and entry.type == "TRANSFER":
                cp = entry.event.get("counterparty") or {}
                if isinstance(cp.get("account_id"), str):
                    state.confirmed_fraud_payees.add(cp["account_id"])
                break


def _money_in(state: SessionState, event: dict) -> dict:
    account = state.accounts[event["account_id"]]
    account.available += event["amount"]  # credited even into a frozen account
    state.money_decisions[event["seq"]] = "APPROVE"
    return {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": account.available,
        "explanation": f"APPROVE: {event['type']} of {event['amount']} credited to {account.account_id} (NONE).",
    }


def _system_decline(state: SessionState, event: dict, account: Account, code: str, why: str) -> dict:
    state.money_decisions[event["seq"]] = "DECLINE"
    return {
        "decision": "DECLINE",
        "reason_codes": [code],
        "matched_rules": [],
        "actions": [],
        "balance_after": account.available,
        "explanation": f"DECLINE: {why} ({code}).",
    }


def _money_out(state: SessionState, event: dict, dt) -> dict:
    """Problem Statement §10.2, steps 2-7."""
    seq = event["seq"]
    amount = event["amount"]
    account = state.accounts[event["account_id"]]

    # 2. Frozen account.
    if account.frozen:
        return _system_decline(state, event, account, "ACCOUNT_FROZEN", f"account {account.account_id} is frozen")
    # 3. Funds.
    if account.available < amount:
        return _system_decline(
            state, event, account, "INSUFFICIENT_FUNDS",
            f"available {account.available} is lower than amount {amount}",
        )

    # 4. Rule engine. Facts are read BEFORE any state change; one lookup per name.
    cache: dict[str, Any] = {}

    def get(name: str) -> Any:
        if name not in cache:
            cache[name] = facts.get_fact(name, event, state)
        return cache[name]

    ruleset = state.ruleset
    fact_values = {name: get(name) for name in facts_read(ruleset)}
    result = run_rules(ruleset, get)
    decision = result.decision
    reasons = list(result.reason_codes)
    note = ""

    # 5. Hold capacity, per Dhaka hour of the event's ts.
    if decision == "HOLD":
        bucket = hour_bucket(dt)
        used = state.hold_count_by_hour.get(bucket, 0)
        capacity = state.config.get("hold_capacity_per_hour", 0)
        if used >= capacity:
            decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            note = f" (rules said HOLD, but capacity {capacity} for hour {bucket} is used up)"
        else:
            state.hold_count_by_hour[bucket] = used + 1

    # 6. Freeze.
    actions: list[dict] = []
    if decision == "DECLINE" and result.freeze:
        actions = [{"type": "FREEZE", "account_id": account.account_id}]
        account.frozen = True

    # 7. Apply.
    rail = event.get("rail") if event["type"] == "TRANSFER" else None
    cp = event.get("counterparty") if event["type"] == "TRANSFER" else None
    cp_account = cp.get("account_id") if isinstance(cp, dict) else None
    if decision == "APPROVE":
        account.available -= amount
        if rail == "INTERNAL" and cp_account in state.accounts:
            state.accounts[cp_account].available += amount
    elif decision == "HOLD":
        account.available -= amount
        state.holds[seq] = Hold(seq, account.account_id, amount, rail, cp_account)
    state.money_decisions[seq] = decision

    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": list(result.matched_rules),
        "actions": actions,
        "balance_after": account.available,
        "facts": fact_values,
        "explanation": _explain(decision, reasons, result.matched_rules, fact_values, note),
    }


def _explain(decision: str, reasons: list[str], matched: list[str], fact_values: dict, note: str) -> str:
    """Night 0 style: 'HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: a=1, b=true.'"""
    by = ", ".join(matched) if matched else "default"
    text = f"{decision} by {by} ({', '.join(reasons)}){note}"
    if fact_values:
        parts = ", ".join(f"{k}={_show(v)}" for k, v in fact_values.items())
        text += f"; facts: {parts}"
    return text + "."


def _show(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)
