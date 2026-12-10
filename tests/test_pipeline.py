"""Pipeline / ledger tests with a fake get_fact."""

from __future__ import annotations

import pytest

from app import facts, pipeline
from app.rules import compiler
from app.rules.types import CompiledRule, CompiledRuleset
from app.state import Account, SessionState

pytestmark = pytest.mark.asyncio

CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def risky(decision="HOLD", reason="ACCOUNT_TAKEOVER", freeze=False, id="R-1", stop=False):
    """A rule matching when fact `risk` is True."""
    return CompiledRule(id, 10, True, {"fact": "risk", "op": "eq", "value": True}, decision, reason, freeze, stop)


def make_state(*rules, capacity=5, balances=None):
    balances = balances or {"A-1": 100_000, "A-2": 5_000}
    accounts = {a: Account(a, "C-" + a, b) for a, b in balances.items()}
    config = {"hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500}
    ruleset = CompiledRuleset("R-T", "APPROVE", "NONE", list(rules))
    return SessionState("S-1", config, accounts, ruleset)


@pytest.fixture
def risk(monkeypatch):
    """Set risk["value"] to drive the fake `risk` fact; records each lookup."""
    box = {"value": False, "calls": []}

    def fake(name, event, state):
        box["calls"].append((name, event["seq"], len(state.history)))
        return box["value"] if name == "risk" else None

    monkeypatch.setattr(facts, "get_fact", fake)
    return box


_seq = iter(range(2, 10_000))


def transfer(amount, account="A-1", rail="NPSB", cp="X-9", ts="2026-12-10T23:20:00+06:00", seq=None):
    return {"session_id": "S-1", "seq": seq or next(_seq), "type": "TRANSFER", "ts": ts, "received_at": ts,
            "customer": CUSTOMER, "account_id": account, "amount": amount, "rail": rail, "device_id": "D-1",
            "geo": "Dhaka", "counterparty": {"account_id": cp, "bank": "B", "name": "N", "first_seen": None}}


def cashout(amount, account="A-1", ts="2026-12-10T23:20:00+06:00"):
    return {"session_id": "S-1", "seq": next(_seq), "type": "MFS_CASHOUT", "ts": ts, "received_at": ts,
            "customer": CUSTOMER, "account_id": account, "amount": amount, "agent_id": "AG", "geo": "Dhaka"}


def salary(amount, account="A-1"):
    ts = "2026-12-10T23:00:00+06:00"
    return {"session_id": "S-1", "seq": next(_seq), "type": "SALARY_CREDIT", "ts": ts, "received_at": ts,
            "customer": CUSTOMER, "account_id": account, "amount": amount, "source": "ACME"}


def verdict(ref, v):
    ts = "2026-12-10T23:50:00+06:00"
    return {"session_id": "S-1", "seq": next(_seq), "type": "ANALYST_VERDICT", "ts": ts, "received_at": ts,
            "ref_seq": ref, "verdict": v}


def simple(type_):
    ts = "2026-12-10T23:00:00+06:00"
    return {"session_id": "S-1", "seq": next(_seq), "type": type_, "ts": ts, "received_at": ts, "customer": CUSTOMER}


# ----------------------------------------------------------------------------
# basic decisions
# ----------------------------------------------------------------------------

async def test_approve_debits(risk):
    st = make_state(risky())
    status, body = await pipeline.process_event(st, transfer(15_000))
    assert status == 200
    assert body["decision"] == "APPROVE" and body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == [] and body["actions"] == []
    assert body["balance_after"] == 85_000 and st.accounts["A-1"].available == 85_000
    assert body["facts"] == {"risk": False}
    assert isinstance(body["explanation"], str)


async def test_hold_reserves_and_records_hold(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(15_000)
    status, body = await pipeline.process_event(st, ev)
    assert (body["decision"], body["reason_codes"], body["matched_rules"]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["R-1"])
    assert body["balance_after"] == 85_000
    hold = st.holds[ev["seq"]]
    assert (hold.account_id, hold.amount, hold.rail, hold.cp_account_id, hold.is_open) == ("A-1", 15_000, "NPSB", "X-9", True)
    assert st.money_decisions[ev["seq"]] == "HOLD"


async def test_decline_changes_nothing(risk):
    risk["value"] = True
    st = make_state(risky("DECLINE"))
    _, body = await pipeline.process_event(st, transfer(15_000))
    assert body["decision"] == "DECLINE" and body["balance_after"] == 100_000 and body["actions"] == []
    assert st.accounts["A-1"].frozen is False


async def test_insufficient_funds(risk):
    risk["value"] = True
    st = make_state(risky("DECLINE", freeze=True))
    _, body = await pipeline.process_event(st, transfer(100_001))
    assert body == {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                    "actions": [], "balance_after": 100_000, "explanation": body["explanation"]}
    assert risk["calls"] == []  # never reached the rule engine


async def test_exact_balance_is_enough(risk):
    st = make_state()
    _, body = await pipeline.process_event(st, transfer(100_000))
    assert body["decision"] == "APPROVE" and body["balance_after"] == 0


async def test_freeze_then_later_declined_and_money_in_still_credits(risk):
    risk["value"] = True
    st = make_state(risky("DECLINE", freeze=True))
    _, body = await pipeline.process_event(st, transfer(10_000))
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert st.accounts["A-1"].frozen

    risk["value"] = False
    _, body = await pipeline.process_event(st, cashout(10))
    assert body["decision"] == "DECLINE" and body["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert body["matched_rules"] == [] and body["actions"] == [] and "facts" not in body

    _, body = await pipeline.process_event(st, salary(5_000))
    assert body["decision"] == "APPROVE" and body["reason_codes"] == ["NONE"]
    assert body["balance_after"] == 105_000 and "facts" not in body


async def test_frozen_checked_before_funds(risk):
    st = make_state()
    st.accounts["A-1"].frozen = True
    _, body = await pipeline.process_event(st, transfer(10**9))
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"]


async def test_hold_rule_with_freeze_does_not_freeze(risk):
    risk["value"] = True
    st = make_state(risky("HOLD", freeze=True))
    _, body = await pipeline.process_event(st, transfer(1_000))
    assert body["actions"] == [] and not st.accounts["A-1"].frozen


async def test_internal_approve_credits_receiver(risk):
    st = make_state()
    _, body = await pipeline.process_event(st, transfer(1_000, rail="INTERNAL", cp="A-2"))
    assert body["balance_after"] == 99_000 and st.accounts["A-2"].available == 6_000


async def test_facts_computed_before_history_append(risk):
    st = make_state(risky())
    ev = transfer(1_000)
    await pipeline.process_event(st, ev)
    assert risk["calls"] == [("risk", ev["seq"], 0)]  # looked up once, history still empty
    assert st.history[-1].seq == ev["seq"] and st.history[-1].event is ev


# ----------------------------------------------------------------------------
# hold capacity
# ----------------------------------------------------------------------------

async def test_hold_capacity_per_dhaka_hour(risk):
    risk["value"] = True
    st = make_state(risky(), capacity=2)
    out = []
    for ts in ("2026-12-10T23:00:00+06:00", "2026-12-10T23:30:00+06:00", "2026-12-10T23:59:59+06:00",
               "2026-12-11T00:00:00+06:00"):
        _, body = await pipeline.process_event(st, transfer(1_000, ts=ts))
        out.append((body["decision"], body["reason_codes"], body["matched_rules"]))
    assert out[0][0] == out[1][0] == "HOLD"
    assert out[2] == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-1"])
    assert out[3][0] == "HOLD"  # a new Dhaka hour
    # capacity-approved one was debited, the holds reserved
    assert st.accounts["A-1"].available == 96_000
    assert st.hold_count_by_hour == {"2026-12-10T23": 2, "2026-12-11T00": 1}


async def test_capacity_does_not_come_back_after_verdict(risk):
    risk["value"] = True
    st = make_state(risky(), capacity=1)
    first = transfer(1_000)
    await pipeline.process_event(st, first)
    await pipeline.process_event(st, verdict(first["seq"], "FRAUD"))
    _, body = await pipeline.process_event(st, transfer(1_000, ts="2026-12-10T23:40:00+06:00"))
    assert body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]


async def test_zero_capacity(risk):
    risk["value"] = True
    st = make_state(risky(), capacity=0)
    _, body = await pipeline.process_event(st, transfer(1_000))
    assert body["decision"] == "APPROVE" and body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]


# ----------------------------------------------------------------------------
# verdicts
# ----------------------------------------------------------------------------

async def test_fraud_verdict_releases_hold_and_confirms_payee(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(15_000, cp="X-771")
    await pipeline.process_event(st, ev)
    status, body = await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    assert (status, body["decision"]) == (200, "ACK")
    assert st.accounts["A-1"].available == 100_000
    assert st.holds[ev["seq"]].is_open is False
    assert st.confirmed_fraud_payees == {"X-771"}


async def test_legit_verdict_captures_hold(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(15_000)
    await pipeline.process_event(st, ev)
    await pipeline.process_event(st, verdict(ev["seq"], "LEGIT"))
    assert st.accounts["A-1"].available == 85_000 and not st.holds[ev["seq"]].is_open
    assert st.confirmed_fraud_payees == set()


async def test_legit_verdict_on_internal_hold_credits_receiver(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(2_000, rail="INTERNAL", cp="A-2")
    await pipeline.process_event(st, ev)
    assert st.accounts["A-2"].available == 5_000  # not credited while held
    await pipeline.process_event(st, verdict(ev["seq"], "LEGIT"))
    assert st.accounts["A-1"].available == 98_000 and st.accounts["A-2"].available == 7_000


async def test_fraud_verdict_on_internal_hold_releases_without_credit(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(2_000, rail="INTERNAL", cp="A-2")
    await pipeline.process_event(st, ev)
    await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    assert st.accounts["A-1"].available == 100_000 and st.accounts["A-2"].available == 5_000
    assert st.confirmed_fraud_payees == {"A-2"}


async def test_repeated_verdict_changes_nothing(risk):
    risk["value"] = True
    st = make_state(risky())
    ev = transfer(15_000)
    await pipeline.process_event(st, ev)
    await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    await pipeline.process_event(st, verdict(ev["seq"], "LEGIT"))
    assert st.accounts["A-1"].available == 100_000


async def test_fraud_verdict_on_approved_transfer_confirms_payee_without_money(risk):
    st = make_state()
    ev = transfer(15_000, cp="X-5")
    await pipeline.process_event(st, ev)
    await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    assert st.accounts["A-1"].available == 85_000
    assert st.confirmed_fraud_payees == {"X-5"}


async def test_fraud_verdict_on_declined_transfer_still_confirms_payee(risk):
    st = make_state()
    ev = transfer(10**9, cp="X-6")  # INSUFFICIENT_FUNDS
    await pipeline.process_event(st, ev)
    await pipeline.process_event(st, verdict(ev["seq"], "FRAUD"))
    assert st.confirmed_fraud_payees == {"X-6"}


async def test_verdict_on_non_transfer_or_unknown_seq(risk):
    risk["value"] = True
    st = make_state(risky())
    co = cashout(1_000)
    await pipeline.process_event(st, co)  # held cash-out
    await pipeline.process_event(st, verdict(co["seq"], "FRAUD"))
    assert st.accounts["A-1"].available == 100_000  # hold released
    assert st.confirmed_fraud_payees == set()  # not a transfer
    login = simple("SIM_SWAP")
    await pipeline.process_event(st, login)
    await pipeline.process_event(st, verdict(login["seq"], "FRAUD"))
    await pipeline.process_event(st, verdict(99_999, "LEGIT"))  # never processed
    assert st.accounts["A-1"].available == 100_000 and st.confirmed_fraud_payees == set()


# ----------------------------------------------------------------------------
# non-money, rules update, session start
# ----------------------------------------------------------------------------

async def test_non_money_events_ack_and_go_to_history(risk):
    st = make_state()
    for t in ("LOGIN", "SIM_SWAP", "DEVICE_CHANGE", "PASSWORD_RESET", "BENEFICIARY_ADD", "SESSION_END"):
        status, body = await pipeline.process_event(st, simple(t))
        assert status == 200 and body == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    assert [h.type for h in st.history][-1] == "SESSION_END" and len(st.history) == 6


def _rules_update(version):
    ts = "2026-12-10T23:10:00+06:00"
    return {"session_id": "S-1", "seq": next(_seq), "type": "RULES_UPDATE", "ts": ts, "received_at": ts,
            "rules": {"version": version, "default": {"decision": "HOLD", "reason": "MULE_ACTIVITY"}, "rules": []}}


async def test_rules_update_replaces_or_keeps(risk, monkeypatch):
    st = make_state()
    status, body = await pipeline.process_event(st, _rules_update("R-2"))
    assert status == 200 and body["decision"] == "ACK" and st.ruleset.version == "R-2"

    async def failing(_json):
        return CompiledRuleset("R-3", "APPROVE", "NONE", [], ok=False)

    monkeypatch.setattr(compiler, "compile_ruleset", failing)
    status, body = await pipeline.process_event(st, _rules_update("R-3"))
    assert status == 200 and body["decision"] == "ACK"  # never 422
    assert st.ruleset.version == "R-2" and st.history[-1].type == "RULES_UPDATE"


def _start():
    ts = "2026-12-10T22:30:00+06:00"
    return {"session_id": "S-1", "seq": 1, "type": "SESSION_START", "ts": ts, "received_at": ts, "config": {
        "night_start": ts, "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 80_000}],
        "rules": {"version": "R-1", "default": {"decision": "HOLD", "reason": "MULE_ACTIVITY"},
                  "rules": [{"id": "X", "priority": 1, "enabled": True, "text": "?"}]}}}


async def test_start_session(risk):
    st, status, body = await pipeline.start_session(_start())
    assert status == 200 and body["decision"] == "ACK"
    assert st.accounts["A-1"].available == 80_000 and not st.accounts["A-1"].frozen
    assert [h.seq for h in st.history] == [1]


async def test_failed_start_session_keeps_night_with_default_only(risk, monkeypatch):
    async def failing(_json):
        return CompiledRuleset("R-1", "APPROVE", "NONE", [], ok=False)

    monkeypatch.setattr(compiler, "compile_ruleset", failing)
    st, status, body = await pipeline.start_session(_start())
    assert status == 200 and body["decision"] == "ACK"  # never 422
    assert st.ruleset.rules == []
    assert (st.ruleset.default_decision, st.ruleset.default_reason) == ("HOLD", "MULE_ACTIVITY")
    _, body = await pipeline.process_event(st, transfer(1_000))
    assert (body["decision"], body["reason_codes"]) == ("HOLD", ["MULE_ACTIVITY"])


# ----------------------------------------------------------------------------
# Night 0, seq 6, with C3's facts faked
# ----------------------------------------------------------------------------

async def test_night0_seq6_with_faked_facts(monkeypatch):
    import json
    from pathlib import Path

    night = json.loads((Path(__file__).resolve().parents[1] / "docs" / "Night_Watch_Night_0.json").read_text())
    by_seq = {d["event"]["seq"]: d for d in night["deliveries"]}
    expected = by_seq[6]["body"]
    monkeypatch.setattr(facts, "get_fact", lambda name, ev, st: expected["facts"].get(name))

    st, _, _ = await pipeline.start_session(by_seq[1]["event"])
    for seq in (2, 3, 4, 5):
        await pipeline.process_event(st, by_seq[seq]["event"])
    status, body = await pipeline.process_event(st, by_seq[6]["event"])
    assert status == 200
    assert body == expected  # including the explanation text
