"""Built-in fact tests, event.* paths, and the Night 0 facts at seq 6."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import pipeline
from app.facts import get_fact
from app.state import Account, HistEntry, SessionState
from app.timeutil import parse_ts

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
TS = "2026-12-10T23:20:00+06:00"


def state(*history):
    st = SessionState("S", {}, {"A-1": Account("A-1", "C-1", 80_000), "A-2": Account("A-2", "C-2", 10)}, None)
    for i, ev in enumerate(history, start=2):
        st.history.append(HistEntry(i, ev["type"], parse_ts(ev["ts"]), ev))
    return st


def transfer(**kw):
    ev = {"session_id": "S", "seq": 50, "type": "TRANSFER", "ts": TS, "received_at": TS, "customer": CUST,
          "account_id": "A-1", "amount": 15_000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
          "counterparty": {"account_id": "X-771", "bank": "B", "name": "N", "first_seen": None}, "memo": None}
    ev.update(kw)
    return ev


def card(**kw):
    ev = {"session_id": "S", "seq": 50, "type": "CARD_TXN", "ts": TS, "received_at": TS, "customer": CUST,
          "account_id": "A-1", "amount": 450, "card_id": "K", "entry_mode": "POS",
          "merchant": {"id": "M", "category": "GROCERY", "country": "BD"}}
    ev.update(kw)
    return ev


def login(**kw):
    ev = {"session_id": "S", "seq": 50, "type": "LOGIN", "ts": TS, "received_at": TS, "customer": CUST,
          "device_id": "D-1", "geo": "Rajshahi", "success": True}
    ev.update(kw)
    return ev


def beneficiary(ts, acc="X-771", customer=CUST):
    return {"session_id": "S", "seq": 0, "type": "BENEFICIARY_ADD", "ts": ts, "received_at": ts, "customer": customer,
            "beneficiary": {"account_id": acc, "bank": "B", "name": "N"}}


# ----------------------------------------------------------------------------
# event.*
# ----------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [
    ("event.amount", 15_000),
    ("event.customer.segment", "SALARIED"),
    ("event.counterparty.account_id", "X-771"),
    ("event.counterparty.first_seen", None),   # null is missing
    ("event.memo", None),
    ("event.merchant.country", None),          # not on a transfer
    ("event.customer.nope", None),
    ("event.amount.deeper", None),
    ("event.received_at", TS),
])
def test_event_paths(name, expected):
    assert get_fact(name, transfer(), state()) == expected


def test_event_empty_string_is_present():
    assert get_fact("event.memo", transfer(memo=""), state()) == ""


def test_event_bool_false_is_present():
    assert get_fact("event.success", login(success=False), state()) is False


# ----------------------------------------------------------------------------
# account / txn
# ----------------------------------------------------------------------------

def test_account_balance_money_out_only():
    st = state()
    assert get_fact("account.balance", transfer(), st) == 80_000
    assert get_fact("account.balance", card(), st) == 80_000
    assert get_fact("account.balance", login(), st) is None
    salary = {**transfer(), "type": "SALARY_CREDIT"}
    assert get_fact("account.balance", salary, st) is None


@pytest.mark.parametrize("ts,hour", [
    ("2026-12-10T23:20:00+06:00", 23), ("2026-12-11T00:00:00+06:00", 0), ("2026-12-11T03:59:59+06:00", 3),
])
def test_txn_hour(ts, hour):
    assert get_fact("txn.hour", transfer(ts=ts), state()) == hour


def test_txn_hour_not_on_login():
    assert get_fact("txn.hour", login(), state()) is None


def test_geo_is_home():
    assert get_fact("txn.geo_is_home", transfer(geo="Rajshahi"), state()) is True
    assert get_fact("txn.geo_is_home", transfer(geo="rajshahi"), state()) is False   # exact
    assert get_fact("txn.geo_is_home", transfer(geo="Dhaka"), state()) is False
    assert get_fact("txn.geo_is_home", card(), state()) is None                     # no geo
    assert get_fact("txn.geo_is_home", login(), state()) is None                    # not money-out


def test_amount_pct_of_monthly_avg():
    assert get_fact("txn.amount_pct_of_monthly_avg", transfer(amount=15_000), state()) == 50
    assert get_fact("txn.amount_pct_of_monthly_avg", transfer(amount=29_999), state()) == 99   # floor
    zero = {**CUST, "avg_monthly_out": 0}
    assert get_fact("txn.amount_pct_of_monthly_avg", transfer(amount=7, customer=zero), state()) == 700
    assert get_fact("txn.amount_pct_of_monthly_avg", login(), state()) is None


# ----------------------------------------------------------------------------
# counterparty.*
# ----------------------------------------------------------------------------

def test_is_new():
    assert get_fact("counterparty.is_new", transfer(), state()) is True
    cp = {"account_id": "X", "bank": "B", "name": "N", "first_seen": "2026-01-01"}
    assert get_fact("counterparty.is_new", transfer(counterparty=cp), state()) is False
    assert get_fact("counterparty.is_new", card(), state()) is None


@pytest.mark.parametrize("ts,first_seen,days", [
    ("2026-12-10T23:20:00+06:00", "2026-12-10", 0),
    ("2026-12-11T00:00:00+06:00", "2026-12-10", 1),   # just past midnight in Dhaka
    ("2026-12-10T23:59:59+06:00", "2026-12-10", 0),
    ("2026-12-10T05:00:00+06:00", "2026-12-09", 1),   # 23:00 UTC the day before; Dhaka date is the 10th
    ("2026-12-10T23:20:00+06:00", "2025-12-10", 365),
])
def test_first_seen_days_on_dhaka_calendar(ts, first_seen, days):
    cp = {"account_id": "X", "bank": "B", "name": "N", "first_seen": first_seen}
    assert get_fact("counterparty.first_seen_days", transfer(ts=ts, counterparty=cp), state()) == days


def test_first_seen_days_missing_when_null():
    assert get_fact("counterparty.first_seen_days", transfer(), state()) is None


def test_confirmed_fraud():
    st = state()
    assert get_fact("counterparty.confirmed_fraud", transfer(), st) is False
    st.confirmed_fraud_payees.add("X-771")
    assert get_fact("counterparty.confirmed_fraud", transfer(), st) is True
    assert get_fact("counterparty.confirmed_fraud", card(), st) is None


def test_mins_since_beneficiary_add_latest_same_customer_and_payee():
    st = state(
        beneficiary("2026-12-10T22:00:00+06:00"),
        beneficiary("2026-12-10T23:00:00+06:00", acc="X-999"),                      # other payee
        beneficiary("2026-12-10T23:10:00+06:00", customer={**CUST, "id": "C-2"}),   # other customer
        beneficiary("2026-12-10T22:47:30+06:00"),                                   # the latest matching
    )
    assert get_fact("counterparty.mins_since_beneficiary_add", transfer(), st) == 32   # 32.5 floored


def test_mins_since_beneficiary_add_missing():
    assert get_fact("counterparty.mins_since_beneficiary_add", transfer(), state()) is None
    assert get_fact("counterparty.mins_since_beneficiary_add", card(), state(beneficiary(TS))) is None


def test_unknown_names_are_missing():
    for name in ("risk.score", "account.frozen", "txn.nope", "f.failed_logins_90m", "", "f."):
        assert get_fact(name, transfer(), state()) is None


# ----------------------------------------------------------------------------
# Night 0
# ----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_night0_facts_at_seq6():
    night = json.loads((Path(__file__).resolve().parents[1] / "docs" / "Night_Watch_Night_0.json").read_text())
    by_seq = {d["event"]["seq"]: d for d in night["deliveries"]}
    st, _, _ = await pipeline.start_session(by_seq[1]["event"])
    for seq in (2, 3, 4, 5):
        await pipeline.process_event(st, by_seq[seq]["event"])
    ev = by_seq[6]["event"]
    assert get_fact("f.mins_since_sim_swap", ev, st) == 15
    assert get_fact("counterparty.is_new", ev, st) is True
    assert get_fact("f.out_count_10m", ev, st) == 0
    assert get_fact("f.failed_logins_45m", ev, st) == 2
    status, body = await pipeline.process_event(st, ev)
    assert (status, body) == (200, by_seq[6]["body"])
