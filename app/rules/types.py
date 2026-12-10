"""Compiled-rule data types.

A condition is a plain dict:

    {"fact", "op", "value"} | {"all": [...]} | {"any": [...]} | {"not": cond}

Ops: ``eq neq gt gte lt lte in not_in contains_any is_missing``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CompiledRule:
    """One rule, compiled from English into an exact `when` condition."""

    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool
    text: str = ""


@dataclass
class CompiledRuleset:
    """A whole ruleset, compiled."""

    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule]  # ALL rules incl. disabled; evaluator sorts/filters
    ok: bool = True  # False only if compilation totally failed


@dataclass
class RuleResult:
    """The outcome of running a ruleset against one event."""

    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool  # any matched DECLINE rule had freeze=True
