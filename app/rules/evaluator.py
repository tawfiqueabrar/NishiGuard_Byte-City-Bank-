"""Rule evaluation — Part 3 (C2).

Conditions are plain dicts (see app/rules/types.py). Semantics follow the Rule
Language PDF §1.3-1.4 exactly:

  * every condition is True or False, nothing ever raises;
  * for every op except is_missing, a missing (None) fact or a fact / value of
    a type the op does not accept gives False, including neq and not_in;
  * types are strict: booleans are not numbers, a string never equals a number.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Callable

from app.rules.types import CompiledRule, CompiledRuleset, RuleResult

Getter = Callable[[str], Any]

# Most severe first. Used by combine().
SEVERITY = {"DECLINE": 3, "HOLD": 2, "APPROVE": 1}


# ----------------------------------------------------------------------------
# strict JSON typing helpers
# ----------------------------------------------------------------------------

def _is_int(x: Any) -> bool:
    """A JSON integer: int but never bool."""
    return type(x) is int


def _json_kind(x: Any) -> str | None:
    """The JSON type of a scalar, or None for anything else."""
    if type(x) is bool:
        return "bool"
    if type(x) is int:
        return "int"
    if isinstance(x, str):
        return "str"
    return None


def _strict_eq(a: Any, b: Any) -> bool:
    """Equal only when both are the same JSON scalar type and equal."""
    ka = _json_kind(a)
    return ka is not None and ka == _json_kind(b) and a == b


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


# ----------------------------------------------------------------------------
# conditions
# ----------------------------------------------------------------------------

def evaluate(cond: dict, get: Getter) -> bool:
    """Evaluate a condition. Never raises: an unexpected shape is False."""
    try:
        return _eval(cond, get)
    except Exception:
        return False


def _eval(cond: Any, get: Getter) -> bool:
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        children = cond["all"]
        return isinstance(children, list) and all(_eval(c, get) for c in children)
    if "any" in cond:
        children = cond["any"]
        return isinstance(children, list) and any(_eval(c, get) for c in children)
    if "not" in cond:
        return not _eval(cond["not"], get)
    if "fact" in cond and "op" in cond:
        name = cond["fact"]
        if not isinstance(name, str):
            return False
        try:
            fact = get(name)
        except Exception:
            fact = None
        return _leaf(fact, cond["op"], cond.get("value"))
    return False


def _leaf(fact: Any, op: Any, value: Any) -> bool:
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False

    if op == "eq":
        return _strict_eq(fact, value)
    if op == "neq":
        kind = _json_kind(fact)
        return kind is not None and kind == _json_kind(value) and fact != value

    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_int(fact) and _is_int(value)):
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value

    if op in ("in", "not_in"):
        if not isinstance(value, list) or _json_kind(fact) is None:
            return False
        found = any(_strict_eq(fact, v) for v in value)
        return found if op == "in" else not found

    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        haystack = _fold(fact)
        return any(_fold(v) in haystack for v in value if isinstance(v, str))

    return False  # unknown op


# ----------------------------------------------------------------------------
# rulesets
# ----------------------------------------------------------------------------

def _ordered(ruleset: CompiledRuleset) -> list[CompiledRule]:
    """Enabled rules in evaluation order: priority, then id by codepoint."""
    enabled = [r for r in ruleset.rules if r.enabled is True]
    return sorted(enabled, key=lambda r: (r.priority, r.id))


def _walk_facts(cond: Any, out: list[str], seen: set[str]) -> None:
    if not isinstance(cond, dict):
        return
    for key in ("all", "any"):
        if key in cond:
            for child in cond[key] if isinstance(cond[key], list) else []:
                _walk_facts(child, out, seen)
            return
    if "not" in cond:
        _walk_facts(cond["not"], out, seen)
        return
    name = cond.get("fact")
    if isinstance(name, str) and not name.startswith("event.") and name not in seen:
        seen.add(name)
        out.append(name)


def facts_read(ruleset: CompiledRuleset) -> list[str]:
    """Non-"event." fact names read by ENABLED rules, in evaluation order, first appearance."""
    out: list[str] = []
    seen: set[str] = set()
    for rule in _ordered(ruleset):
        _walk_facts(rule.when, out, seen)
    return out


def combine(matched: list[CompiledRule], default: tuple[str, str]) -> RuleResult:
    """Turn the matched rules into one result.

    The spec does not say how several matches with different decisions
    combine, so this is OUR CHOICE, kept here so it is easy to change:
      * decision     = the most severe matched decision (DECLINE > HOLD > APPROVE);
                       this agrees with pipeline step 6, which freezes when
                       "any matched DECLINE rule" has freeze=true;
      * reason_codes = matched rules' reasons in evaluation order, deduplicated,
                       with "NONE" dropped when any real reason exists
                       (["NONE"] when nothing else is left);
      * freeze       = any matched DECLINE rule with freeze=true.
    No match: the ruleset default, `default` = (decision, reason).
    """
    if not matched:
        return RuleResult(default[0], [default[1]], [], False)

    decision = max((r.decision for r in matched), key=lambda d: SEVERITY.get(d, 0))
    reasons: list[str] = []
    for r in matched:
        if r.reason not in reasons:
            reasons.append(r.reason)
    real = [x for x in reasons if x != "NONE"]
    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched)
    return RuleResult(decision, real or ["NONE"], [r.id for r in matched], freeze)


def run_rules(ruleset: CompiledRuleset, get: Getter) -> RuleResult:
    """Run the enabled rules in order; a matching stop rule ends the walk."""
    matched: list[CompiledRule] = []
    for rule in _ordered(ruleset):
        if evaluate(rule.when, get):
            matched.append(rule)
            if rule.stop:
                break
    return combine(matched, (ruleset.default_decision, ruleset.default_reason))
