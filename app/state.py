"""In-memory bank state for one simulated night."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from app.rules.types import CompiledRuleset


@dataclass
class Account:
    """One account of the night."""

    account_id: str
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    """A reserved (held) amount on an account, created by a HOLD decision."""

    seq: int
    account_id: str
    amount: int
    rail: str | None = None
    cp_account_id: str | None = None
    is_open: bool = True


@dataclass
class HistEntry:
    """One processed, valid, non-duplicate event."""

    seq: int
    type: str
    dt: datetime
    event: dict  # the raw request dict (never mutated)


@dataclass
class SessionState:
    """Bank state of one night.

    Ordering state (next_seq, buffer, dedupe) lives in `app.session`.
    """

    session_id: str
    config: dict
    accounts: dict[str, Account]
    ruleset: "CompiledRuleset"
    history: list[HistEntry] = field(default_factory=list)
    holds: dict[int, Hold] = field(default_factory=dict)  # by seq
    hold_count_by_hour: dict[str, int] = field(default_factory=dict)  # hour_bucket -> final HOLDs
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    money_decisions: dict[int, str] = field(default_factory=dict)  # seq -> final decision
