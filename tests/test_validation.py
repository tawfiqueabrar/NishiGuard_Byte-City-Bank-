"""Validation tests: every 400 code, every event type.

Valid events are built from `docs/Night_Watch_Night_0.json`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import validation
from app.errors import ApiError
from app.main import app
from app.state import Account, SessionState

DOCS = Path(__file__).resolve().parents[1] / "docs"
NIGHT_0 = json.loads((DOCS / "Night_Watch_Night_0.json").read_text())

DELIVERIES = NIGHT_0["deliveries"]
BY_SEQ = {d["event"]["seq"]: d["event"] for d in DELIVERIES}

TS = "2026-12-10T23:20:00+06:00"
RECEIVED = "2026-12-10T23:20:03+06:00"

CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}


def envelope(**overrides) -> dict:
    """A valid envelope with sensible defaults.

    The default type is LOGIN, which needs a customer block.
    """
    ev = {
        "session_id": "S-TEST",
        "seq": 1,
        "received_at": RECEIVED,
        "ts": TS,
        "type": "LOGIN",
        "customer": copy.deepcopy(CUSTOMER),
    }
    ev.update(overrides)
    return ev


def night0(seq: int) -> dict:
    """A deep copy of one real event from Night 0."""
    return copy.deepcopy(BY_SEQ[seq])


def session_start(seq: int = 1) -> dict:
    return night0(seq)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def assert_code(fn, code: str, *args, **kwargs):
    """Assert that `fn` raises ApiError with the given 400 code."""
    with pytest.raises(ApiError) as excinfo:
        fn(*args, **kwargs)
    assert excinfo.value.code == code
    assert excinfo.value.status == 400
    return excinfo.value


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def make_state() -> SessionState:
    """A one-account session state, for validate_accounts."""
    from app.rules.types import CompiledRuleset

    return SessionState(
        session_id="S-TEST",
        config={},
        accounts={"A-113": Account("A-113", "C-113", 80000)},
        ruleset=CompiledRuleset("R-1", "APPROVE", "NONE", []),
    )


# --------------------------------------------------------------------------
# parse_body
# --------------------------------------------------------------------------

def test_parse_body_accepts_an_object():
    assert validation.parse_body(b'{"a": 1}') == {"a": 1}


def test_parse_body_rejects_broken_json():
    assert_code(validation.parse_body, "MALFORMED_JSON", b'{"bad json"')


def test_parse_body_rejects_a_json_array():
    assert_code(validation.parse_body, "MALFORMED_JSON", b"[1, 2, 3]")


def test_parse_body_rejects_a_json_scalar():
    assert_code(validation.parse_body, "MALFORMED_JSON", b'"hello"')


def test_parse_body_rejects_empty_bytes():
    assert_code(validation.parse_body, "MALFORMED_JSON", b"")


# --------------------------------------------------------------------------
# envelope
# --------------------------------------------------------------------------

def test_valid_event_passes():
    validation.validate_event(night0(6))


def test_missing_session_id():
    ev = envelope()
    del ev["session_id"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_null_session_id():
    assert_code(validation.validate_event, "MISSING_FIELD", envelope(session_id=None))


def test_empty_session_id_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(session_id=""))


def test_non_string_session_id_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(session_id=7))


def test_missing_seq():
    ev = envelope()
    del ev["seq"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_null_seq():
    assert_code(validation.validate_event, "MISSING_FIELD", envelope(seq=None))


def test_seq_must_be_an_int():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(seq="1"))


def test_seq_zero_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(seq=0))


def test_negative_seq_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(seq=-3))


def test_bool_seq_is_not_an_int():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(seq=True))


def test_missing_type():
    ev = envelope()
    del ev["type"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_null_type():
    assert_code(validation.validate_event, "MISSING_FIELD", envelope(type=None))


def test_non_string_type_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(type=3))


def test_missing_ts():
    ev = envelope()
    del ev["ts"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_null_ts():
    assert_code(validation.validate_event, "MISSING_FIELD", envelope(ts=None))


def test_bad_ts_format_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(ts="2026-12-10 23:20:00"))


def test_ts_without_offset_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(ts="2026-12-10T23:20:00"))


def test_ts_with_wrong_offset_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(ts="2026-12-10T23:20:00+00:00"))


def test_impossible_ts_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(ts="2026-13-45T99:99:99+06:00"))


def test_missing_received_at():
    ev = envelope()
    del ev["received_at"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_bad_received_at_is_invalid():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(received_at="yesterday"))


# --------------------------------------------------------------------------
# UNKNOWN_TYPE
# --------------------------------------------------------------------------

def test_unknown_type():
    assert_code(validation.validate_event, "UNKNOWN_TYPE", envelope(type="ROBBERY"))


def test_lowercase_type_is_unknown():
    assert_code(validation.validate_event, "UNKNOWN_TYPE", envelope(type="login"))


# --------------------------------------------------------------------------
# customer block
# --------------------------------------------------------------------------

def test_missing_customer_block():
    ev = envelope()
    del ev["customer"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_null_customer_block():
    assert_code(validation.validate_event, "MISSING_FIELD", envelope(customer=None))


def test_customer_block_must_be_an_object():
    assert_code(validation.validate_event, "INVALID_FIELD", envelope(customer="C-113"))


@pytest.mark.parametrize(
    "field",
    ["id", "segment", "age_band", "account_age_days", "last_active_days", "avg_monthly_out", "home_geo"],
)
def test_customer_block_missing_field(field):
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    del ev["customer"][field]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


@pytest.mark.parametrize(
    "field", ["id", "segment", "age_band", "account_age_days", "last_active_days", "avg_monthly_out", "home_geo"]
)
def test_customer_block_null_field(field):
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"][field] = None
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_bad_segment():
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["segment"] = "CRYPTO_BRO"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_bad_age_band():
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["age_band"] = "65-70"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_account_age_days_must_be_an_int():
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["account_age_days"] = "1460"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_bool_account_age_days_is_not_an_int():
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["account_age_days"] = True
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_avg_monthly_out_may_be_zero():
    ev = envelope(type="SIM_SWAP", customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["avg_monthly_out"] = 0
    validation.validate_event(ev)


def test_last_active_days_must_be_an_int():
    ev = envelope(customer=copy.deepcopy(CUSTOMER))
    ev["customer"]["last_active_days"] = 1.5
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_unknown_extra_fields_are_ignored():
    ev = envelope(type="SIM_SWAP", customer=copy.deepcopy(CUSTOMER), surprise={"a": 1}, other="x")
    validation.validate_event(ev)


# --------------------------------------------------------------------------
# LOGIN
# --------------------------------------------------------------------------

def test_login_valid():
    ev = night0(2)
    validation.validate_event(ev)


def test_login_missing_device_id():
    ev = night0(2)
    del ev["device_id"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_login_missing_geo():
    ev = night0(2)
    del ev["geo"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_login_success_must_be_a_bool():
    ev = night0(2)
    ev["success"] = "false"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_login_success_int_is_not_a_bool():
    ev = night0(2)
    ev["success"] = 0
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


# --------------------------------------------------------------------------
# SIM_SWAP / DEVICE_CHANGE / PASSWORD_RESET / BENEFICIARY_ADD
# --------------------------------------------------------------------------

def test_sim_swap_valid():
    validation.validate_event(night0(4))


def test_sim_swap_missing_customer():
    ev = night0(4)
    del ev["customer"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_device_change_valid():
    ev = envelope(type="DEVICE_CHANGE", customer=copy.deepcopy(CUSTOMER),
                  old_device_id="D-1", new_device_id="D-2")
    validation.validate_event(ev)


def test_device_change_missing_new_device_id():
    ev = envelope(type="DEVICE_CHANGE", customer=copy.deepcopy(CUSTOMER), old_device_id="D-1")
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_password_reset_valid():
    ev = envelope(type="PASSWORD_RESET", customer=copy.deepcopy(CUSTOMER),
                  device_id="D-1", method="OTP")
    validation.validate_event(ev)


def test_password_reset_missing_method():
    ev = envelope(type="PASSWORD_RESET", customer=copy.deepcopy(CUSTOMER), device_id="D-1")
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_beneficiary_add_valid():
    ev = envelope(type="BENEFICIARY_ADD", customer=copy.deepcopy(CUSTOMER),
                  beneficiary={"account_id": "X-1", "bank": "EBL", "name": "Nid"})
    validation.validate_event(ev)


def test_beneficiary_add_missing_name():
    ev = envelope(type="BENEFICIARY_ADD", customer=copy.deepcopy(CUSTOMER),
                  beneficiary={"account_id": "X-1", "bank": "EBL"})
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_beneficiary_add_bad_block():
    ev = envelope(type="BENEFICIARY_ADD", customer=copy.deepcopy(CUSTOMER), beneficiary="X-1")
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


# --------------------------------------------------------------------------
# money events
# --------------------------------------------------------------------------

def test_transfer_valid():
    validation.validate_event(night0(6))


def test_transfer_missing_amount():
    ev = night0(6)
    del ev["amount"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_amount_must_be_a_positive_int():
    ev = night0(6)
    ev["amount"] = 0
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_negative_amount_is_invalid():
    ev = night0(6)
    ev["amount"] = -1
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_string_amount_is_invalid():
    ev = night0(6)
    ev["amount"] = "15000"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_bool_amount_is_invalid():
    ev = night0(6)
    ev["amount"] = True
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_unknown_rail():
    ev = night0(6)
    ev["rail"] = "SWIFT"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_missing_rail():
    ev = night0(6)
    del ev["rail"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_missing_device_id():
    ev = night0(6)
    del ev["device_id"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_missing_geo():
    ev = night0(6)
    del ev["geo"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_missing_counterparty():
    ev = night0(6)
    del ev["counterparty"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_counterparty_missing_bank():
    ev = night0(6)
    del ev["counterparty"]["bank"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_counterparty_missing_first_seen_key():
    ev = night0(6)
    del ev["counterparty"]["first_seen"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_transfer_counterparty_null_first_seen_is_allowed():
    ev = night0(6)
    ev["counterparty"]["first_seen"] = None
    validation.validate_event(ev)


def test_transfer_counterparty_first_seen_must_be_a_date():
    ev = night0(6)
    ev["counterparty"]["first_seen"] = "10-12-2026"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_transfer_counterparty_first_seen_rejects_impossible_date():
    ev = night0(6)
    ev["counterparty"]["first_seen"] = "2026-02-30"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_memo_may_be_absent():
    ev = night0(6)
    del ev["memo"]
    validation.validate_event(ev)


def test_memo_may_be_null():
    ev = night0(6)
    ev["memo"] = None
    validation.validate_event(ev)


def test_memo_must_be_a_string():
    ev = night0(6)
    ev["memo"] = 42
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_mfs_cashout_valid():
    ev = envelope(type="MFS_CASHOUT", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=5000, agent_id="AG-1", geo="Dhaka")
    validation.validate_event(ev)


def test_mfs_cashout_missing_agent_id():
    ev = envelope(type="MFS_CASHOUT", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=5000, geo="Dhaka")
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_card_txn_valid():
    ev = envelope(type="CARD_TXN", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=1200, card_id="CARD-1",
                  merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
                  entry_mode="POS")
    validation.validate_event(ev)


def test_card_txn_bad_entry_mode():
    ev = envelope(type="CARD_TXN", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=1200, card_id="CARD-1",
                  merchant={"id": "M-1", "category": "GROCERY", "country": "BD"},
                  entry_mode="MAGNETIC")
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_card_txn_missing_merchant_category():
    ev = envelope(type="CARD_TXN", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=1200, card_id="CARD-1",
                  merchant={"id": "M-1", "country": "BD"}, entry_mode="POS")
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_bill_pay_valid():
    ev = envelope(type="BILL_PAY", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=900, biller_category="ELECTRICITY")
    validation.validate_event(ev)


def test_bill_pay_missing_biller_category():
    ev = envelope(type="BILL_PAY", customer=copy.deepcopy(CUSTOMER), account_id="A-113", amount=900)
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_salary_credit_valid():
    ev = envelope(type="SALARY_CREDIT", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=45000, source="ACME LTD")
    validation.validate_event(ev)


def test_salary_credit_missing_source():
    ev = envelope(type="SALARY_CREDIT", customer=copy.deepcopy(CUSTOMER), account_id="A-113", amount=45000)
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_remittance_in_valid():
    ev = envelope(type="REMITTANCE_IN", customer=copy.deepcopy(CUSTOMER), account_id="A-113",
                  amount=25000, source_country="ARE")
    validation.validate_event(ev)


def test_remittance_in_missing_source_country():
    ev = envelope(type="REMITTANCE_IN", customer=copy.deepcopy(CUSTOMER), account_id="A-113", amount=25000)
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


# --------------------------------------------------------------------------
# ANALYST_VERDICT
# --------------------------------------------------------------------------

def test_analyst_verdict_valid():
    ev = envelope(type="ANALYST_VERDICT", customer=copy.deepcopy(CUSTOMER), ref_seq=6, verdict="FRAUD")
    validation.validate_event(ev)


def test_analyst_verdict_does_not_need_a_customer_block():
    # The spec's per-type table lists only ref_seq and verdict for this type.
    ev = envelope(type="ANALYST_VERDICT", ref_seq=6, verdict="FRAUD")
    del ev["customer"]
    validation.validate_event(ev)


def test_analyst_verdict_bad_verdict():
    ev = envelope(type="ANALYST_VERDICT", customer=copy.deepcopy(CUSTOMER), ref_seq=6, verdict="MAYBE")
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_analyst_verdict_ref_seq_must_be_positive_int():
    ev = envelope(type="ANALYST_VERDICT", customer=copy.deepcopy(CUSTOMER), ref_seq=0, verdict="LEGIT")
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_analyst_verdict_missing_ref_seq():
    ev = envelope(type="ANALYST_VERDICT", customer=copy.deepcopy(CUSTOMER), verdict="LEGIT")
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


# --------------------------------------------------------------------------
# SESSION_START config
# --------------------------------------------------------------------------

def test_session_start_valid():
    validation.validate_event(session_start())


def test_session_start_missing_config():
    ev = session_start()
    del ev["config"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_null_config():
    ev = session_start()
    ev["config"] = None
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_bad_night_start():
    ev = session_start()
    ev["config"]["night_start"] = "2026-12-10"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_bad_night_end():
    ev = session_start()
    ev["config"]["night_end"] = "tomorrow"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_missing_hold_capacity():
    ev = session_start()
    del ev["config"]["hold_capacity_per_hour"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_negative_hold_capacity():
    ev = session_start()
    ev["config"]["hold_capacity_per_hour"] = -1
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_hold_capacity_may_be_zero():
    ev = session_start()
    ev["config"]["hold_capacity_per_hour"] = 0
    validation.validate_event(ev)


def test_session_start_missing_gap_timeout():
    ev = session_start()
    del ev["config"]["gap_timeout_ms"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_zero_gap_timeout_is_invalid():
    ev = session_start()
    ev["config"]["gap_timeout_ms"] = 0
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_missing_accounts():
    ev = session_start()
    del ev["config"]["accounts"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_account_missing_balance():
    ev = session_start()
    del ev["config"]["accounts"][0]["balance"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_negative_balance():
    ev = session_start()
    ev["config"]["accounts"][0]["balance"] = -100
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_balance_may_be_zero():
    ev = session_start()
    ev["config"]["accounts"][0]["balance"] = 0
    validation.validate_event(ev)


def test_session_start_account_missing_customer_id():
    ev = session_start()
    del ev["config"]["accounts"][0]["customer_id"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_missing_rules():
    ev = session_start()
    del ev["config"]["rules"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rules_missing_version():
    ev = session_start()
    del ev["config"]["rules"]["version"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rules_missing_default():
    ev = session_start()
    del ev["config"]["rules"]["default"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rules_bad_default_decision():
    ev = session_start()
    ev["config"]["rules"]["default"]["decision"] = "MAYBE"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_rules_missing_list():
    ev = session_start()
    del ev["config"]["rules"]["rules"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rule_missing_id():
    ev = session_start()
    del ev["config"]["rules"]["rules"][0]["id"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rule_missing_priority():
    ev = session_start()
    del ev["config"]["rules"]["rules"][0]["priority"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rule_missing_enabled():
    ev = session_start()
    del ev["config"]["rules"]["rules"][0]["enabled"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_session_start_rule_non_bool_enabled():
    ev = session_start()
    ev["config"]["rules"]["rules"][0]["enabled"] = "yes"
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_session_start_rule_missing_text():
    ev = session_start()
    del ev["config"]["rules"]["rules"][0]["text"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


# --------------------------------------------------------------------------
# RULES_UPDATE
# --------------------------------------------------------------------------

def test_rules_update_valid():
    validation.validate_event(night0(5))


def test_rules_update_missing_rules():
    ev = night0(5)
    del ev["rules"]
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_rules_update_null_rules():
    ev = night0(5)
    ev["rules"] = None
    assert_code(validation.validate_event, "MISSING_FIELD", ev)


def test_rules_update_bad_rule_text_type():
    ev = night0(5)
    ev["rules"]["rules"][0]["text"] = 5
    assert_code(validation.validate_event, "INVALID_FIELD", ev)


def test_rules_update_does_not_need_a_customer():
    ev = night0(5)
    assert "customer" not in ev
    validation.validate_event(ev)


# --------------------------------------------------------------------------
# SESSION_END
# --------------------------------------------------------------------------

def test_session_end_valid():
    validation.validate_event(night0(7))


def test_session_end_needs_no_other_field():
    ev = envelope(type="SESSION_END")
    validation.validate_event(ev)


# --------------------------------------------------------------------------
# validate_accounts
# --------------------------------------------------------------------------

def test_validate_accounts_accepts_a_known_account():
    ev = night0(6)
    validation.validate_accounts(ev, make_state())


def test_validate_accounts_rejects_an_unknown_account():
    ev = night0(6)
    ev["account_id"] = "A-999"
    assert_code(validation.validate_accounts, "UNKNOWN_ACCOUNT", ev, make_state())


def test_validate_accounts_ignores_non_money_events():
    ev = night0(2)
    ev["account_id"] = "A-999"
    validation.validate_accounts(ev, make_state())


def test_validate_accounts_rejects_unknown_internal_counterparty():
    ev = night0(6)
    ev["rail"] = "INTERNAL"
    ev["counterparty"]["account_id"] = "A-999"
    assert_code(validation.validate_accounts, "UNKNOWN_ACCOUNT", ev, make_state())


def test_validate_accounts_accepts_known_internal_counterparty():
    ev = night0(6)
    ev["rail"] = "INTERNAL"
    ev["counterparty"]["account_id"] = "A-113"
    validation.validate_accounts(ev, make_state())


def test_validate_accounts_allows_external_counterparty_on_nons_internal_rail():
    ev = night0(6)
    ev["counterparty"]["account_id"] = "X-771"
    validation.validate_accounts(ev, make_state())


# --------------------------------------------------------------------------
# HTTP layer
# --------------------------------------------------------------------------

def test_health(client: TestClient):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_http_malformed_json(client: TestClient):
    response = client.post("/decide", content=b'{"bad json"')
    assert response.status_code == 400
    assert response.json() == {"error": "MALFORMED_JSON"}


def test_http_unknown_type(client: TestClient):
    response = client.post("/decide", json=envelope(type="ROBBERY"))
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_TYPE"}


def test_http_session_start_acks(client: TestClient):
    response = client.post("/decide", json=session_start())
    assert response.status_code == 200
    assert response.json() == {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def test_http_unknown_session(client: TestClient):
    response = client.post("/decide", json=envelope(type="SIM_SWAP", session_id="S-NOPE", seq=2))
    assert response.status_code == 400
    assert response.json() == {"error": "UNKNOWN_SESSION"}


def test_http_missing_field(client: TestClient):
    ev = envelope()
    del ev["seq"]
    response = client.post("/decide", json=ev)
    assert response.status_code == 400
    assert response.json() == {"error": "MISSING_FIELD"}
