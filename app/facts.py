"""Fact lookup — Part 4 (C3).

`get_fact(name, event, state)` returns a fact's value or None when it is
missing (absent, null, not applicable to this event, or not a keyword).

Called BEFORE the current event is appended to `state.history` and BEFORE its
money effect is applied (CONTRACTS §9).
"""

from __future__ import annotations

from typing import Any, Callable

from app import features
from app.constants import MONEY_OUT
from app.features import get_path
from app.state import SessionState
from app.timeutil import dhaka_date, dhaka_hour, minutes_between, parse_date, parse_ts


def get_fact(name: str, event: dict, state: SessionState) -> Any:
    """Return the value of a fact, or None when it is missing."""
    try:
        if not isinstance(name, str):
            return None
        if name.startswith("event."):
            return get_path(event, name[len("event."):])
        if name.startswith("f."):
            return features.compute(name, event, state)
        builtin = BUILTINS.get(name)
        return builtin(event, state) if builtin is not None else None
    except Exception:
        # A fact never breaks a decision: anything unexpected is "missing".
        return None


# ----------------------------------------------------------------------------
# built-ins (Rule Language §1.5)
# ----------------------------------------------------------------------------

def _money_out(fn: Callable[[dict, SessionState], Any]) -> Callable[[dict, SessionState], Any]:
    return lambda ev, st: fn(ev, st) if ev.get("type") in MONEY_OUT else None


def _transfer(fn: Callable[[dict, SessionState], Any]) -> Callable[[dict, SessionState], Any]:
    return lambda ev, st: fn(ev, st) if ev.get("type") == "TRANSFER" else None


def _balance(ev: dict, st: SessionState) -> int | None:
    account = st.accounts.get(ev.get("account_id"))
    return account.available if account is not None else None


def _hour(ev: dict, st: SessionState) -> int:
    return dhaka_hour(parse_ts(ev["ts"]))


def _geo_is_home(ev: dict, st: SessionState) -> bool | None:
    geo = ev.get("geo")
    home = get_path(ev, "customer.home_geo")
    if geo is None or home is None:  # CARD_TXN / BILL_PAY carry no geo
        return None
    return geo == home


def _amount_pct(ev: dict, st: SessionState) -> int | None:
    amount = ev.get("amount")
    avg = get_path(ev, "customer.avg_monthly_out")
    if type(amount) is not int or type(avg) is not int:
        return None
    return amount * 100 // max(1, avg)


def _cp_account(ev: dict) -> str | None:
    return get_path(ev, "counterparty.account_id")


def _is_new(ev: dict, st: SessionState) -> bool:
    return get_path(ev, "counterparty.first_seen") is None


def _first_seen_days(ev: dict, st: SessionState) -> int | None:
    first_seen = get_path(ev, "counterparty.first_seen")
    if first_seen is None:
        return None
    return (dhaka_date(parse_ts(ev["ts"])) - parse_date(first_seen)).days


def _confirmed_fraud(ev: dict, st: SessionState) -> bool | None:
    payee = _cp_account(ev)
    if payee is None:
        return None
    return payee in st.confirmed_fraud_payees


def _mins_since_beneficiary_add(ev: dict, st: SessionState) -> int | None:
    payee = _cp_account(ev)
    customer = get_path(ev, "customer.id")
    if payee is None or customer is None:
        return None
    for entry in reversed(st.history):  # the latest one
        past = entry.event
        if (entry.type == "BENEFICIARY_ADD"
                and get_path(past, "customer.id") == customer
                and get_path(past, "beneficiary.account_id") == payee):
            return minutes_between(entry.dt, parse_ts(ev["ts"]))
    return None


BUILTINS: dict[str, Callable[[dict, SessionState], Any]] = {
    "account.balance": _money_out(_balance),
    "txn.hour": _money_out(_hour),
    "txn.geo_is_home": _money_out(_geo_is_home),
    "txn.amount_pct_of_monthly_avg": _money_out(_amount_pct),
    "counterparty.is_new": _transfer(_is_new),
    "counterparty.first_seen_days": _transfer(_first_seen_days),
    "counterparty.confirmed_fraud": _transfer(_confirmed_fraud),
    "counterparty.mins_since_beneficiary_add": _transfer(_mins_since_beneficiary_add),
}
