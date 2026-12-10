"""Feature engine (f.*) — Part 4 (C3).

Every feature of the Rule Language keyword table (PDF §2) is ONE row of
`SPECS`; `compute()` is the only code that evaluates them. Semantics
(Rule Language §1.6):

  * candidates are `state.history`: processed, valid, non-duplicate events
    in seq order; the current event is not in it;
  * a past event counts only if it has the same value (same JSON type) as the
    current event at the key; if the current event has no value at the key the
    feature is missing (None); past events without a value never count;
  * window W: past ts in [t - W, t], both ends included; None = whole night;
  * include_current: the current event also counts if it qualifies;
  * "minutes since" are whole minutes, rounded down;
  * names that are not in SPECS (e.g. f.failed_logins_90m) are missing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from app.timeutil import minutes_between, parse_ts

_ABSENT = object()

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
CASHOUT = frozenset({"MFS_CASHOUT"})
CARD = frozenset({"CARD_TXN"})
LOGIN = frozenset({"LOGIN"})
TRANSFER = frozenset({"TRANSFER"})


def get_path(obj: Any, path: str) -> Any:
    """Walk a dotted path; absent or null gives None ("" is present)."""
    for part in path.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
        if obj is None:
            return None
    return obj


def _scalar_key(value: Any) -> tuple[str, Any] | None:
    """(JSON type, value) so that 1, True and "1" never compare equal."""
    if value is None:
        return None
    if type(value) is bool:
        return ("bool", value)
    if type(value) is int:
        return ("int", value)
    if isinstance(value, str):
        return ("str", value)
    return ("other", repr(value))


def _amount(ev: dict) -> int | None:
    a = ev.get("amount")
    return a if type(a) is int else None


# ----------------------------------------------------------------------------
# filters
# ----------------------------------------------------------------------------

def _failed(ev: dict) -> bool:
    return ev.get("success") is False


def _succeeded(ev: dict) -> bool:
    return ev.get("success") is True


def _amount_at_least(n: int) -> Callable[[dict], bool]:
    return lambda ev: _amount(ev) is not None and _amount(ev) >= n


def _amount_at_most(n: int) -> Callable[[dict], bool]:
    return lambda ev: _amount(ev) is not None and _amount(ev) <= n


def _first_seen_missing(ev: dict) -> bool:
    return get_path(ev, "counterparty.first_seen") is None


# ----------------------------------------------------------------------------
# the spec table
# ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Spec:
    agg: str                       # count | sum | max | distinct | last_value | mins_since
    types: frozenset[str]
    key: str                       # dotted path shared with the current event
    window_min: int | None         # None = the whole night
    include_current: bool = False
    filter: Callable[[dict], bool] | None = None
    value_path: str | None = None  # sum / max / distinct / last_value
    empty: Any = 0                 # value when nothing counts (0 or None)


def _count(types, key, w, flt=None, inc=False):
    return Spec("count", types, key, w, inc, flt)


def _sum(types, key, w, flt=None, inc=False):
    return Spec("sum", types, key, w, inc, flt, "amount")


def _max(types, key, w, inc=False):
    return Spec("max", types, key, w, inc, None, "amount", None)


def _distinct(types, key, w, value_path, inc=False):
    return Spec("distinct", types, key, w, inc, None, value_path)


def _last(types, key, value_path):
    return Spec("last_value", types, key, None, False, None, value_path, None)


def _since(types, key, flt=None):
    return Spec("mins_since", types, key, None, False, flt, None, None)


SPECS: dict[str, Spec] = {
    # MFS cash-outs
    "f.agents_90m": _distinct(CASHOUT, "account_id", 90, "agent_id", inc=True),
    "f.cash_count_60m": _count(CASHOUT, "customer.id", 60),
    "f.cash_max_45m": _max(CASHOUT, "account_id", 45),
    "f.cashouts_10m": _count(CASHOUT, "account_id", 10),
    # bills
    "f.bills_20m": _count(frozenset({"BILL_PAY"}), "account_id", 20),
    # cards
    "f.card_30m": _count(CARD, "card_id", 30),
    "f.card_cnt_5m": _count(CARD, "card_id", 5),
    "f.card_count_10m": _count(CARD, "card_id", 10),
    "f.card_txn_15m": _count(CARD, "card_id", 15),
    "f.card_max_120m": _max(CARD, "card_id", 120, inc=True),
    "f.card_max_30m": _max(CARD, "card_id", 30),
    "f.small_card_10m": _count(CARD, "card_id", 10, _amount_at_most(100)),
    # payees
    "f.cp_senders_30m": _distinct(TRANSFER, "counterparty.account_id", 30, "account_id", inc=True),
    "f.payers_60m": _distinct(TRANSFER, "counterparty.account_id", 60, "account_id"),
    "f.senders_15m": _distinct(TRANSFER, "counterparty.account_id", 15, "account_id", inc=True),
    "f.senders_to_cp_60m": _distinct(TRANSFER, "counterparty.account_id", 60, "account_id", inc=True),
    # customers and devices
    "f.cust_amt_60m": _sum(frozenset({"TRANSFER", "LOGIN"}), "customer.id", 60),
    "f.dev_big_60m": _count(frozenset({"TRANSFER", "MFS_CASHOUT"}), "device_id", 60, _amount_at_least(10_000)),
    "f.dev_fail_30m": _count(LOGIN, "device_id", 30, _failed),
    "f.dev_people_60m": _distinct(frozenset({"LOGIN", "TRANSFER"}), "device_id", 60, "customer.id"),
    "f.devices_60m": _distinct(LOGIN, "customer.id", 60, "device_id"),
    "f.failed_25m": _count(LOGIN, "customer.id", 25, _failed),
    **{f"f.failed_logins_{n}m": _count(LOGIN, "customer.id", n, _failed) for n in (20, 30, 45, 60)},
    # outgoing money of an account
    "f.out_cnt_60m": _count(OUT4, "account_id", 60),
    **{f"f.out_count_{n}m": _count(OUT4, "account_id", n) for n in (10, 15, 20, 25, 30)},
    **{f"f.out_sum_{n}m": _sum(OUT4, "account_id", n) for n in (15, 30, 60, 90)},
    "f.out_sum_30m_inc": _sum(OUT4, "account_id", 30, inc=True),
    "f.out_new_sum_90m": _sum(TRANSFER, "account_id", 90, _first_seen_missing),
    "f.tr_max_60m": _max(TRANSFER, "account_id", 60),
    # latest values
    "f.last_memo": _last(TRANSFER, "account_id", "memo"),
    "f.last_out_memo": _last(frozenset({"TRANSFER", "MFS_CASHOUT"}), "account_id", "memo"),
    "f.last_reset_method": _last(frozenset({"PASSWORD_RESET"}), "customer.id", "method"),
    "f.new_device": _last(frozenset({"DEVICE_CHANGE"}), "customer.id", "new_device_id"),
    # minutes since
    "f.mins_since_device_change": _since(frozenset({"DEVICE_CHANGE"}), "customer.id"),
    "f.mins_since_fail": _since(LOGIN, "customer.id", _failed),
    "f.mins_since_login": _since(LOGIN, "customer.id", _succeeded),
    "f.mins_since_out": _since(OUT4, "account_id"),
    "f.mins_since_reset": _since(frozenset({"PASSWORD_RESET"}), "customer.id"),
    "f.mins_since_sim_swap": _since(frozenset({"SIM_SWAP"}), "customer.id"),
}


# ----------------------------------------------------------------------------
# the engine
# ----------------------------------------------------------------------------

def compute(name: str, event: dict, state, now: datetime | None = None) -> Any:
    """Value of feature `name` for the current event, or None when missing."""
    spec = SPECS.get(name)
    if spec is None:
        return None
    key = _scalar_key(get_path(event, spec.key))
    if key is None:
        return None
    if now is None:
        now = parse_ts(event["ts"])

    def qualifies(ev: dict) -> bool:
        return (ev.get("type") in spec.types
                and _scalar_key(get_path(ev, spec.key)) == key
                and (spec.filter is None or spec.filter(ev)))

    # matching past events, in seq order, each with its time
    start = now - timedelta(minutes=spec.window_min) if spec.window_min is not None else None
    matches: list[tuple[datetime, dict]] = []
    for entry in state.history:
        if start is not None and not (start <= entry.dt <= now):
            continue
        if qualifies(entry.event):
            matches.append((entry.dt, entry.event))

    if spec.agg == "mins_since":
        return minutes_between(matches[-1][0], now) if matches else None
    if spec.agg == "last_value":
        # the latest one only; if it lacks the field, missing (do not look further back)
        return get_path(matches[-1][1], spec.value_path) if matches else None

    events = [ev for _, ev in matches]
    if spec.include_current and qualifies(event):
        events.append(event)

    if spec.agg == "count":
        return len(events)
    if spec.agg == "sum":
        return sum(a for a in (_amount(ev) for ev in events) if a is not None)
    if spec.agg == "max":
        amounts = [a for a in (_amount(ev) for ev in events) if a is not None]
        return max(amounts) if amounts else spec.empty
    if spec.agg == "distinct":
        values = {_scalar_key(get_path(ev, spec.value_path)) for ev in events}
        values.discard(None)
        return len(values)
    return None
