"""Stateless 400-level validation of incoming events.

Every rejection raises `ApiError(400, <code>)` with one of:

    MALFORMED_JSON  - the body is not JSON, or not a JSON object
    MISSING_FIELD   - a required field is absent or null
    INVALID_FIELD   - a field has the wrong type or an impossible value
    UNKNOWN_TYPE    - `type` is not one of the 15 event types
    UNKNOWN_ACCOUNT - a money event names an account the night does not have

Rules of the house:
  * booleans are NOT integers (`type(x) is int`, never `isinstance`),
  * `memo` may be absent or null,
  * `counterparty.first_seen` must be PRESENT but may be null,
  * unknown extra fields are ignored,
  * type-specific fields only apply to their own type.
"""

from __future__ import annotations

import json
from typing import Any

from app import constants
from app.errors import ApiError
from app.timeutil import parse_date, parse_ts


def _missing(field: str) -> ApiError:
    return ApiError(400, "MISSING_FIELD")


def _invalid(field: str) -> ApiError:
    return ApiError(400, "INVALID_FIELD")


# --------------------------------------------------------------------------
# small typed accessors
# --------------------------------------------------------------------------

def _req(ev: dict, field: str) -> Any:
    """Fetch a required, non-null field or raise MISSING_FIELD."""
    value = ev.get(field, _MISSING)
    if value is _MISSING or value is None:
        raise _missing(field)
    return value


def _req_str(ev: dict, field: str) -> str:
    value = _req(ev, field)
    if not isinstance(value, str):
        raise _invalid(field)
    return value


def _req_int(ev: dict, field: str, *, minimum: int | None = None) -> int:
    value = _req(ev, field)
    if type(value) is not int:  # bool is not an int
        raise _invalid(field)
    if minimum is not None and value < minimum:
        raise _invalid(field)
    return value


def _req_bool(ev: dict, field: str) -> bool:
    value = _req(ev, field)
    if type(value) is not bool:
        raise _invalid(field)
    return value


def _req_enum(ev: dict, field: str, allowed: set[str] | frozenset[str]) -> str:
    value = _req_str(ev, field)
    if value not in allowed:
        raise _invalid(field)
    return value


def _req_ts(ev: dict, field: str) -> str:
    value = _req(ev, field)
    if not isinstance(value, str):
        raise _invalid(field)
    try:
        parse_ts(value)
    except ValueError:
        raise _invalid(field) from None
    return value


def _req_obj(ev: dict, field: str) -> dict:
    value = _req(ev, field)
    if not isinstance(value, dict):
        raise _invalid(field)
    return value


def _req_list(ev: dict, field: str) -> list:
    value = _req(ev, field)
    if not isinstance(value, list):
        raise _invalid(field)
    return value


class _Missing:
    """Sentinel for "the key is not in the dict at all"."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "<MISSING>"


_MISSING = _Missing()


# --------------------------------------------------------------------------
# body parsing
# --------------------------------------------------------------------------

def parse_body(raw: bytes) -> dict:
    """Turn raw request bytes into a JSON object.

    Raises ApiError(400, "MALFORMED_JSON") if the body is not JSON or is not a
    JSON object.
    """
    if isinstance(raw, (bytes, bytearray)):
        try:
            text = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(400, "MALFORMED_JSON") from None
    else:  # tolerate a str for direct calls in tests
        text = raw
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        raise ApiError(400, "MALFORMED_JSON") from None
    if not isinstance(parsed, dict):
        raise ApiError(400, "MALFORMED_JSON")
    return parsed


# --------------------------------------------------------------------------
# event validation
# --------------------------------------------------------------------------

def validate_event(ev: dict) -> None:
    """Validate one event. Raises ApiError(400, ...) on any problem."""
    if not isinstance(ev, dict):
        raise ApiError(400, "MALFORMED_JSON")

    # (a) envelope
    session_id = _req_str(ev, "session_id")
    if not session_id:
        raise _invalid("session_id")
    _req_int(ev, "seq", minimum=1)
    event_type = _req_str(ev, "type")
    _req_ts(ev, "ts")
    _req_ts(ev, "received_at")

    # (b) known type
    if event_type not in constants.EVENT_TYPES:
        raise ApiError(400, "UNKNOWN_TYPE")

    # (c) type-specific required fields
    _validate_type_fields(ev, event_type)


def _validate_type_fields(ev: dict, event_type: str) -> None:
    if event_type == "SESSION_START":
        _validate_config(_req_obj(ev, "config"))
        return

    if event_type == "RULES_UPDATE":
        _validate_ruleset(_req_obj(ev, "rules"))
        return

    if event_type == "SESSION_END":
        return

    if event_type == "ANALYST_VERDICT":
        # Fields besides the envelope: ref_seq (int), verdict (FRAUD/LEGIT).
        _req_int(ev, "ref_seq", minimum=1)
        _req_enum(ev, "verdict", constants.VERDICTS)
        return

    if event_type == "BENEFICIARY_ADD":
        _validate_customer(_req_obj(ev, "customer"))
        beneficiary = _req_obj(ev, "beneficiary")
        _req_str(beneficiary, "account_id")
        _req_str(beneficiary, "bank")
        _req_str(beneficiary, "name")
        return

    if event_type == "BILL_PAY":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_str(ev, "biller_category")
        return

    if event_type == "CARD_TXN":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_str(ev, "card_id")
        merchant = _req_obj(ev, "merchant")
        _req_str(merchant, "id")
        _req_str(merchant, "category")
        _req_str(merchant, "country")
        _req_enum(ev, "entry_mode", constants.ENTRY_MODES)
        return

    if event_type == "DEVICE_CHANGE":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "old_device_id")
        _req_str(ev, "new_device_id")
        return

    if event_type == "LOGIN":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "device_id")
        _req_str(ev, "geo")
        _req_bool(ev, "success")
        return

    if event_type == "MFS_CASHOUT":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_str(ev, "agent_id")
        _req_str(ev, "geo")
        _validate_optional_memo(ev)
        return

    if event_type == "PASSWORD_RESET":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "device_id")
        _req_str(ev, "method")
        return

    if event_type == "REMITTANCE_IN":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_str(ev, "source_country")
        return

    if event_type == "SALARY_CREDIT":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_str(ev, "source")
        return

    if event_type == "SIM_SWAP":
        _validate_customer(_req_obj(ev, "customer"))
        return

    if event_type == "TRANSFER":
        _validate_customer(_req_obj(ev, "customer"))
        _req_str(ev, "account_id")
        _req_int(ev, "amount", minimum=1)
        _req_enum(ev, "rail", constants.RAILS)
        _req_str(ev, "device_id")
        _req_str(ev, "geo")
        _validate_counterparty(_req_obj(ev, "counterparty"))
        _validate_optional_memo(ev)
        return

    # Unreachable: `type` was already checked against EVENT_TYPES.
    raise ApiError(400, "UNKNOWN_TYPE")


def _validate_optional_memo(ev: dict) -> None:
    """`memo` may be absent or null; if present and non-null it must be a str."""
    memo = ev.get("memo", _MISSING)
    if memo is _MISSING or memo is None:
        return
    if not isinstance(memo, str):
        raise _invalid("memo")


def _validate_counterparty(cp: dict) -> None:
    _req_str(cp, "account_id")
    _req_str(cp, "bank")
    _req_str(cp, "name")
    # The KEY must exist, but null is allowed; non-null must be a strict date.
    if "first_seen" not in cp:
        raise _missing("first_seen")
    first_seen = cp["first_seen"]
    if first_seen is None:
        return
    if not isinstance(first_seen, str):
        raise _invalid("first_seen")
    try:
        parse_date(first_seen)
    except ValueError:
        raise _invalid("first_seen") from None


def _validate_customer(customer: dict) -> None:
    """The customer block: id, segment, age_band, account_age_days, ..."""
    _req_str(customer, "id")
    _req_enum(customer, "segment", constants.SEGMENTS)
    _req_enum(customer, "age_band", constants.AGE_BANDS)
    _req_int(customer, "account_age_days", minimum=0)
    _req_int(customer, "last_active_days", minimum=0)
    _req_int(customer, "avg_monthly_out", minimum=0)
    _req_str(customer, "home_geo")


def _validate_ruleset(ruleset: dict) -> None:
    """A ruleset: version, default{decision, reason}, rules[list]."""
    _req_str(ruleset, "version")
    default = _req_obj(ruleset, "default")
    _req_enum(default, "decision", constants.DECISIONS)
    _req_str(default, "reason")

    rules = _req_list(ruleset, "rules")
    for rule in rules:
        if not isinstance(rule, dict):
            raise _invalid("rules")
        _req_str(rule, "id")
        _req_int(rule, "priority")
        if type(rule.get("enabled", _MISSING)) is not bool:
            if rule.get("enabled", _MISSING) is _MISSING or rule.get("enabled") is None:
                raise _missing("enabled")
            raise _invalid("enabled")
        _req_str(rule, "text")


def _validate_config(config: dict) -> None:
    """The SESSION_START config block."""
    _req_ts(config, "night_start")
    _req_ts(config, "night_end")
    _req_int(config, "hold_capacity_per_hour", minimum=0)
    _req_int(config, "gap_timeout_ms", minimum=1)

    accounts = _req_list(config, "accounts")
    for account in accounts:
        if not isinstance(account, dict):
            raise _invalid("accounts")
        _req_str(account, "account_id")
        _req_str(account, "customer_id")
        _req_int(account, "balance", minimum=0)

    _validate_ruleset(_req_obj(config, "rules"))


# --------------------------------------------------------------------------
# stateful account validation
# --------------------------------------------------------------------------

def validate_accounts(ev: dict, state) -> None:
    """Check that a money event names accounts the night actually has.

    Raises ApiError(400, "UNKNOWN_ACCOUNT") when the money event's
    `account_id` is unknown, or when an INTERNAL transfer names a
    `counterparty.account_id` the night does not have.
    """
    event_type = ev.get("type")
    if event_type not in constants.MONEY:
        return

    account_id = ev.get("account_id")
    if not isinstance(account_id, str) or account_id not in state.accounts:
        raise ApiError(400, "UNKNOWN_ACCOUNT")

    if event_type == "TRANSFER" and ev.get("rail") == "INTERNAL":
        counterparty = ev.get("counterparty")
        cp_account_id = counterparty.get("account_id") if isinstance(counterparty, dict) else None
        if not isinstance(cp_account_id, str) or cp_account_id not in state.accounts:
            raise ApiError(400, "UNKNOWN_ACCOUNT")
