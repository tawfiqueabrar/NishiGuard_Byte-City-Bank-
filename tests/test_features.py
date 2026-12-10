"""Feature engine tests: every f.* keyword, windows, keys, include_current, traps."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app import features
from app.rules.keywords import KEYWORDS
from app.state import Account, HistEntry, SessionState
from app.timeutil import DHAKA, parse_ts

NOW = datetime(2026, 12, 10, 23, 0, 0, tzinfo=DHAKA)
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}
OTHER = {**CUST, "id": "C-2"}


def ts(mins_before: float) -> str:
    return (NOW - timedelta(minutes=mins_before)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def E(type_, before=0, **fields):
    ev = {"session_id": "S", "seq": 0, "type": type_, "ts": ts(before), "received_at": ts(before), "customer": CUST}
    ev.update(fields)
    return ev


def tr(before=0, amount=1000, acc="A-1", cp="X-1", first_seen=None, **kw):
    return E("TRANSFER", before, account_id=acc, amount=amount, rail="NPSB", device_id=kw.pop("device_id", "D-1"),
             geo="Dhaka", counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}, **kw)


def co(before=0, amount=1000, acc="A-1", agent="AG-1", **kw):
    return E("MFS_CASHOUT", before, account_id=acc, amount=amount, agent_id=agent, geo="Dhaka", **kw)


def card(before=0, amount=500, acc="A-1", card_id="CARD-1"):
    return E("CARD_TXN", before, account_id=acc, amount=amount, card_id=card_id,
             merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS")


def bill(before=0, amount=500, acc="A-1"):
    return E("BILL_PAY", before, account_id=acc, amount=amount, biller_category="GAS")


def login(before=0, success=True, device="D-1", **kw):
    return E("LOGIN", before, device_id=device, geo="Dhaka", success=success, **kw)


def run(name, history, current):
    st = SessionState("S", {}, {"A-1": Account("A-1", "C-1", 10**6)}, None)
    for i, ev in enumerate(history, start=2):
        ev = {**ev, "seq": i}
        st.history.append(HistEntry(i, ev["type"], parse_ts(ev["ts"]), ev))
    return features.compute(name, current, st)


# (feature, history, current, expected)
CASES = [
    # --- counts, windows both ends included -------------------------------
    ("f.out_count_10m", [tr(10), co(5), card(1), bill(0)], tr(), 4),
    ("f.out_count_10m", [tr(11)], tr(), 0),
    ("f.out_count_10m", [tr(10, acc="A-2")], tr(), 0),               # other account
    ("f.out_count_10m", [login(1)], tr(), 0),                         # not OUT4
    ("f.out_count_15m", [tr(15), tr(16)], tr(), 1),
    ("f.out_count_20m", [tr(20), tr(21)], tr(), 1),
    ("f.out_count_25m", [tr(25), tr(26)], tr(), 1),
    ("f.out_count_30m", [tr(30), tr(31)], tr(), 1),
    ("f.out_cnt_60m", [bill(60), card(61)], co(), 1),
    ("f.out_count_10m", [tr(-1)], tr(), 0),                           # past event with a later ts
    ("f.out_count_10m", [tr(0)], tr(), 1),                            # same instant counts
    ("f.out_count_10m", [tr(1)], login(), None),                      # current has no account_id
    ("f.bills_20m", [bill(20), bill(21), tr(1)], bill(), 1),
    ("f.cashouts_10m", [co(10), co(11), co(1, acc="A-2")], co(), 1),
    ("f.cash_count_60m", [co(60, acc="A-1"), co(30, acc="A-9"), co(61)], co(), 2),  # keyed by customer
    ("f.cash_count_60m", [co(5, customer=OTHER)], co(), 0),
    ("f.card_30m", [card(30), card(31), card(1, card_id="CARD-2")], card(), 1),
    ("f.card_cnt_5m", [card(5), card(6)], card(), 1),
    ("f.card_count_10m", [card(10), card(11)], card(), 1),
    ("f.card_txn_15m", [card(15), card(16)], card(), 1),
    ("f.card_30m", [card(1)], tr(), None),                            # transfer has no card_id
    ("f.small_card_10m", [card(1, amount=100), card(2, amount=101), card(11, amount=1)], card(), 1),
    ("f.failed_logins_20m", [login(20, False), login(21, False), login(1, True)], tr(), 1),
    ("f.failed_logins_30m", [login(30, False), login(31, False)], tr(), 1),
    ("f.failed_logins_45m", [login(45, False), login(10, False), login(46, False)], tr(), 2),
    ("f.failed_logins_60m", [login(60, False), login(5, False, customer=OTHER)], tr(), 1),
    ("f.failed_logins_90m", [login(1, False)], tr(), None),           # undefined window
    ("f.failed_25m", [login(25, False), login(26, False)], tr(), 1),
    ("f.dev_fail_30m", [login(30, False, device="D-1", customer=OTHER), login(1, False, device="D-2")], tr(), 1),
    ("f.dev_big_60m", [tr(60, amount=10_000), tr(1, amount=9_999), tr(61, amount=50_000)], tr(), 1),
    ("f.dev_big_60m", [tr(1, amount=20_000)], co(), None),            # cash-outs have no device_id
    ("f.dev_big_60m", [co(1, amount=20_000)], tr(), 0),               # past cash-outs never count
    ("f.dev_big_60m", [tr(1, amount=20_000, device_id="D-2")], tr(), 0),
    # --- sums -----------------------------------------------------------------
    ("f.out_sum_15m", [tr(15, 100), co(5, 200), tr(16, 999)], tr(amount=7), 300),
    ("f.out_sum_30m", [card(30, 50), bill(31, 999)], tr(), 50),
    ("f.out_sum_60m", [tr(60, 1), tr(61, 1)], tr(), 1),
    ("f.out_sum_90m", [tr(90, 2), tr(91, 2)], tr(), 2),
    ("f.out_sum_30m", [], tr(), 0),
    ("f.out_sum_30m_inc", [tr(30, 100), tr(31, 100)], tr(amount=5), 105),
    ("f.out_sum_30m_inc", [], tr(amount=5), 5),
    ("f.out_new_sum_90m", [tr(1, 100), tr(2, 200, first_seen="2025-01-01"), tr(91, 400)], tr(), 100),
    ("f.out_new_sum_90m", [{**tr(1, 300), "counterparty": {"account_id": "X", "bank": "B", "name": "N"}}], tr(), 300),
    ("f.cust_amt_60m", [tr(60, 100, acc="A-2"), login(1), tr(61, 5)], tr(), 100),  # logins skipped (no amount)
    ("f.cust_amt_60m", [tr(5, 100, customer=OTHER)], tr(), 0),
    # --- max ------------------------------------------------------------------
    ("f.tr_max_60m", [tr(60, 500), tr(10, 300), tr(61, 900), co(1, 999)], tr(), 500),
    ("f.tr_max_60m", [], tr(), None),
    ("f.cash_max_45m", [co(45, 700), co(46, 900)], co(), 700),
    ("f.card_max_30m", [card(30, 80), card(31, 90)], card(amount=1000), 80),
    ("f.card_max_120m", [card(120, 80)], card(amount=1000), 1000),     # current also counts
    ("f.card_max_120m", [], card(amount=5), 5),
    ("f.card_max_30m", [], card(amount=5), None),
    # --- distinct ------------------------------------------------------------
    ("f.agents_90m", [co(90, agent="AG-1"), co(5, agent="AG-1"), co(91, agent="AG-3")], co(agent="AG-2"), 2),
    ("f.agents_90m", [], co(agent="AG-2"), 1),
    ("f.agents_90m", [co(1, agent="1")], co(agent=1), 2),             # 1 and "1" differ
    ("f.cp_senders_30m", [tr(30, acc="A-2"), tr(5, acc="A-2"), tr(31, acc="A-3")], tr(acc="A-1"), 2),
    ("f.payers_60m", [tr(60, acc="A-2"), tr(5, acc="A-3"), tr(1, acc="A-2", cp="X-9")], tr(acc="A-1"), 2),
    ("f.senders_15m", [tr(15, acc="A-2"), tr(16, acc="A-3")], tr(acc="A-2"), 1),
    ("f.senders_to_cp_60m", [tr(60, acc="A-2")], tr(acc="A-1"), 2),
    ("f.dev_people_60m", [login(1, customer=OTHER), tr(5), login(61, customer={**CUST, "id": "C-3"})], tr(), 2),
    ("f.dev_people_60m", [login(1, device="D-2", customer=OTHER)], tr(), 0),
    ("f.devices_60m", [login(1, device="D-1"), login(2, device="D-2"), login(3, device="D-2"), login(61, device="D-3")],
     tr(), 2),
    # --- last value -------------------------------------------------------------
    ("f.last_memo", [tr(500, memo="first"), tr(1, memo="latest")], tr(), "latest"),
    ("f.last_memo", [tr(5, memo="old"), tr(1)], tr(), None),          # latest has no memo: do not look back
    ("f.last_memo", [tr(5, memo="old"), tr(1, memo=None)], tr(), None),
    ("f.last_memo", [tr(1, memo="")], tr(), ""),                       # "" is present
    ("f.last_memo", [co(1, memo="cash")], tr(), None),
    ("f.last_out_memo", [tr(5, memo="t"), co(1, memo="cash")], tr(), "cash"),
    ("f.last_reset_method", [E("PASSWORD_RESET", 900, device_id="D", method="SMS_OTP"),
                             E("PASSWORD_RESET", 1, device_id="D", method="CALL_CENTER")], tr(), "CALL_CENTER"),
    ("f.new_device", [E("DEVICE_CHANGE", 5, old_device_id="D-1", new_device_id="D-9")], tr(), "D-9"),
    ("f.new_device", [E("DEVICE_CHANGE", 5, customer=OTHER, old_device_id="D-1", new_device_id="D-9")], tr(), None),
    # --- minutes since ----------------------------------------------------------
    ("f.mins_since_sim_swap", [E("SIM_SWAP", 15)], tr(), 15),
    ("f.mins_since_sim_swap", [E("SIM_SWAP", 300), E("SIM_SWAP", 15.5)], tr(), 15),  # floor, latest
    ("f.mins_since_sim_swap", [], tr(), None),
    ("f.mins_since_device_change", [E("DEVICE_CHANGE", 1000, old_device_id="a", new_device_id="b")], tr(), 1000),
    ("f.mins_since_fail", [login(30, False), login(2, True)], tr(), 30),
    ("f.mins_since_login", [login(30, False), login(2, True)], tr(), 2),
    ("f.mins_since_out", [bill(42), login(1)], co(), 42),
    ("f.mins_since_reset", [E("PASSWORD_RESET", 7, device_id="D", method="X")], tr(), 7),
    # --- unknown --------------------------------------------------------------
    ("f.risk_score", [tr(1)], tr(), None),
]


@pytest.mark.parametrize("name,history,current,expected", CASES,
                         ids=[f"{c[0]}-{i}" for i, c in enumerate(CASES)])
def test_feature(name, history, current, expected):
    got = run(name, history, current)
    assert got == expected and type(got) is type(expected)


def test_include_current_only_where_the_pdf_says():
    inc = {n for n, s in features.SPECS.items() if s.include_current}
    assert inc == {"f.agents_90m", "f.card_max_120m", "f.cp_senders_30m", "f.senders_15m",
                   "f.senders_to_cp_60m", "f.out_sum_30m_inc"}


def test_every_feature_keyword_has_a_spec_row():
    keyword_features = {k for k, v in KEYWORDS.items() if v.kind == "feature"}
    assert keyword_features == set(features.SPECS)


def test_every_feature_is_tested():
    assert {c[0] for c in CASES} >= set(features.SPECS)


def test_current_event_not_in_history_is_not_double_counted():
    current = tr()
    assert run("f.out_sum_30m_inc", [], current) == 1000
