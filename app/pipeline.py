"""Decision pipeline — Part 3 stub.

Part 1 behaviour:
  * `start_session` builds the `SessionState` from the SESSION_START config,
    compiles the ruleset and returns `(state, 200, ack_body())`,
  * `process_event` returns `(200, ack_body())` and appends a `HistEntry`.

Part 3 replaces this with the ledger, holds, verdicts, freezes and the real
decision pipeline.
"""

from __future__ import annotations

from app.constants import ack_body
from app.rules.compiler import compile_ruleset
from app.state import Account, HistEntry, SessionState
from app.timeutil import parse_ts


async def start_session(event: dict) -> tuple[SessionState, int, dict]:
    """Create the session state for a SESSION_START event."""
    config = event.get("config") or {}

    accounts: dict[str, Account] = {}
    for raw in config.get("accounts") or []:
        accounts[raw["account_id"]] = Account(
            account_id=raw["account_id"],
            customer_id=raw["customer_id"],
            available=raw["balance"],
            frozen=False,
        )

    ruleset = await compile_ruleset(config.get("rules") or {})

    state = SessionState(
        session_id=event.get("session_id", ""),
        config=config,
        accounts=accounts,
        ruleset=ruleset,
    )
    return state, 200, ack_body()


async def process_event(state: SessionState, event: dict) -> tuple[int, dict]:
    """Process one non-start event. Appends it to the night history."""
    state.history.append(
        HistEntry(
            seq=event.get("seq"),
            type=event.get("type", ""),
            dt=parse_ts(event["ts"]),
            event=event,
        )
    )
    return 200, ack_body()
