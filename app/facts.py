"""Fact lookup — Part 4 stub.

`get_fact` returns None for everything in Part 1; Part 4 implements the real
built-in facts (`event.*`, `account.*`, `txn.*`, `counterparty.*`) and the
`f.*` feature engine.
"""

from __future__ import annotations

from typing import Any

from app.state import SessionState


def get_fact(name: str, event: dict, state: SessionState) -> Any:
    """Return the value of a fact, or None when it is missing.

    In Part 1 every fact is missing, so this always returns None.
    """
    return None
