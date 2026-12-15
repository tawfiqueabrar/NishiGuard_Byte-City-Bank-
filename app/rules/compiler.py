"""English rule compiler — Part 5 (C4).

Per rule text the lookup order is:
    in-memory cache (sha256 of the text) -> overrides.OVERRIDES
    -> deterministic parser (app/rules/parser.py, instant) -> LLM
(`NO_OVERRIDES=1` / `NO_PARSER=1` skip a stage, for testing the LLM path).

Every LLM answer goes through `validate()`. A failing answer is retried once
with the errors appended; if it still fails (or the LLM is unavailable, or
the time budget runs out) the rule compiles to `{"any": []}` (never matches)
and we log loudly. `compile_ruleset` never raises and returns ok=True for any
ruleset of usable shape: an ACK earns that event's checks, a 422 never does.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from app import constants
from app.rules import llm, parser
from app.rules.keywords import KEYWORDS, is_known
from app.rules.types import CompiledRule, CompiledRuleset

try:  # P2 owns this module; another branch may add entries.
    from app.rules.overrides import OVERRIDES
except ImportError:  # pragma: no cover
    OVERRIDES = {}

logger = logging.getLogger("night_watch.compiler")

COMPILE_BUDGET_S = float(os.environ.get("COMPILE_BUDGET_S", "6.5"))  # inside the 8 s HTTP limit
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
LIST_OPS = {"in", "not_in", "contains_any"}
INT_OPS = {"gt", "gte", "lt", "lte"}
MAX_DEPTH = 5
NEVER = {"any": []}

# Published enum values may appear in a rule as plain words, so they need not be quoted in the text.
ENUM_STRINGS = (set(constants.SEGMENTS) | set(constants.AGE_BANDS) | set(constants.RAILS)
                | set(constants.ENTRY_MODES) | set(constants.VERDICTS) | set(constants.EVENT_TYPES)
                | set(constants.DECISIONS) | set(constants.REASONS))

_cache: dict[str, dict] = {}                 # text hash -> compiled rule dict
_tasks: dict[str, asyncio.Task] = {}         # text hash -> in-flight compile
_warned_no_key = False


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------------
# prompt
# ----------------------------------------------------------------------------

_SYSTEM: str | None = None


def system_prompt() -> str:
    """prompt.md with the keyword table generated from KEYWORDS."""
    global _SYSTEM
    if _SYSTEM is None:
        template = (Path(__file__).with_name("prompt.md")).read_text(encoding="utf-8")
        table = "\n".join(f"{k.name} | {k.type} | {k.description}" for k in KEYWORDS.values())
        _SYSTEM = template.replace("{{KEYWORDS}}", table)
    return _SYSTEM


# ----------------------------------------------------------------------------
# validation
# ----------------------------------------------------------------------------

def normalize(obj: Any) -> Any:
    """Accept the PDF's {"when", "then": {...}, "stop"} shape as well as the flat one."""
    if isinstance(obj, dict) and isinstance(obj.get("then"), dict):
        flat = {k: v for k, v in obj.items() if k != "then"}
        for key in ("decision", "reason", "freeze"):
            flat.setdefault(key, obj["then"].get(key))
        obj = flat
    if isinstance(obj, dict) and obj.get("freeze") is None and "freeze" in obj:
        obj = {**obj, "freeze": False}
    return obj


def validate(obj: Any, text: str) -> list[str]:
    """Errors in an LLM answer for rule `text`; [] means valid."""
    if not isinstance(obj, dict):
        return ["the answer must be a JSON object"]
    errors: list[str] = []
    if obj.get("decision") not in constants.DECISIONS:
        errors.append(f"decision must be one of {sorted(constants.DECISIONS)}")
    if obj.get("reason") not in constants.REASONS:
        errors.append(f"reason must be one of {sorted(constants.REASONS)}")
    if type(obj.get("freeze")) is not bool:
        errors.append("freeze must be true or false")
    elif obj["freeze"] and obj.get("decision") != "DECLINE":
        errors.append("freeze can only be true with DECLINE")
    if type(obj.get("stop")) is not bool:
        errors.append("stop must be true or false")
    if "when" not in obj:
        errors.append("missing 'when'")
    else:
        text_ints = {int(m) for m in re.findall(r"-?\d+", text)}
        _check(obj["when"], 0, text, text_ints, errors)
    return errors


def _check(cond: Any, depth: int, text: str, text_ints: set[int], errors: list[str]) -> None:
    if not isinstance(cond, dict):
        errors.append(f"a condition must be an object, got {json.dumps(cond)[:60]}")
        return
    for key in ("all", "any"):
        if key in cond:
            if depth >= MAX_DEPTH:
                errors.append("nesting deeper than 5 levels")
                return
            if not isinstance(cond[key], list):
                errors.append(f"'{key}' must be a list")
                return
            for child in cond[key]:
                _check(child, depth + 1, text, text_ints, errors)
            return
    if "not" in cond:
        if depth >= MAX_DEPTH:
            errors.append("nesting deeper than 5 levels")
            return
        _check(cond["not"], depth + 1, text, text_ints, errors)
        return

    fact, op, value = cond.get("fact"), cond.get("op"), cond.get("value")
    if not isinstance(fact, str) or not (is_known(fact) or fact.startswith("unknown.")):
        errors.append(f"fact {fact!r} is not in the keyword table (use unknown.<name> for undefined things)")
    if op not in OPS:
        errors.append(f"op {op!r} is not valid")
        return
    if op == "is_missing":
        return
    if op in LIST_OPS:
        if not isinstance(value, list):
            errors.append(f"{op} needs a list value")
            return
        if op == "contains_any" and not all(isinstance(v, str) for v in value):
            errors.append("contains_any needs a list of strings")
        scalars = value
    elif op in INT_OPS:
        if type(value) is not int:
            errors.append(f"{op} needs an integer value (booleans are not integers)")
            return
        scalars = [value]
    else:
        if isinstance(value, (list, dict)):
            errors.append(f"{op} needs a single value, not a list")
            return
        scalars = [value]

    for v in scalars:
        if type(v) is int and v not in text_ints:
            errors.append(f"the number {v} does not appear in the rule text")
        elif isinstance(v, str) and v not in ENUM_STRINGS and v not in text:
            errors.append(f"the string {v!r} does not appear in the rule text")


# ----------------------------------------------------------------------------
# compiling one text
# ----------------------------------------------------------------------------

def _from_override(text: str) -> dict | None:
    if os.environ.get("NO_OVERRIDES") == "1":
        return None
    o = OVERRIDES.get(text)
    if o is None:
        return None
    return {"when": o.get("when", NEVER), "decision": o.get("decision"), "reason": o.get("reason"),
            "freeze": bool(o.get("freeze", False)), "stop": bool(o.get("stop", False))}


def _from_parser(text: str) -> dict | None:
    """Deterministic compile (instant). None when the parser is not confident."""
    if os.environ.get("NO_PARSER") == "1":
        return None
    try:
        result = parser.parse_rule(text)
    except parser.ParseError as exc:
        logger.warning("parser declined (%s); asking the LLM: %.100s", exc, text)
        return None
    except Exception:
        logger.exception("parser crashed; asking the LLM")
        return None
    errors = validate(result, text)
    if errors:
        logger.warning("parser output failed validation %s; asking the LLM", errors)
        return None
    return {k: result[k] for k in ("when", "decision", "reason", "freeze", "stop")}


RETRY_WINDOW_S = float(os.environ.get("LLM_RETRY_WINDOW_S", "120"))


def _transient(exc: Exception) -> bool:
    """Rate limits, overload and timeouts are worth waiting out."""
    msg = str(exc)
    return any(code in msg for code in ("429", "503", "500", "502", "504", "timeout"))


async def _ask_llm(text: str) -> dict | None:
    global _warned_no_key
    if not llm.configured():
        if not _warned_no_key:
            logger.warning("LLM_API_KEY is not set: rules not in the overrides compile to never-match")
            _warned_no_key = True
        return None
    user = f"Text: {text}\nJSON:"
    loop = asyncio.get_running_loop()
    give_up_at = loop.time() + RETRY_WINDOW_S
    backoff = 1.0
    errors: list[str] = []
    attempt = 0
    while attempt < 2:
        prompt = user if not errors else (
            f"{user}\n\nYour previous answer was invalid:\n- " + "\n- ".join(errors)
            + "\nFix these and answer again with one JSON object.")
        try:
            answer = normalize(await llm.complete_json(system_prompt(), prompt))
        except llm.LLMError as exc:
            if _transient(exc) and loop.time() + backoff < give_up_at:
                # Rate-limited or overloaded: keep trying in the background. If this
                # misses the request's budget, the late swap installs the result.
                logger.warning("LLM busy (%s); retrying in %.0fs", str(exc)[:40], backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 20.0)
                continue
            attempt += 1
            logger.error("LLM compile failed (attempt %d): %s", attempt, str(exc)[:120])
            errors = [f"the reply could not be used ({str(exc)[:80]})"]
            continue
        attempt += 1
        errors = validate(answer, text)
        if not errors:
            return {k: answer[k] for k in ("when", "decision", "reason", "freeze", "stop")}
        logger.warning("LLM answer invalid (attempt %d): %s", attempt, errors)
    logger.error("RULE NOT COMPILED, it will never match: %.120s", text)
    return None


async def compile_text(text: str) -> dict | None:
    """Compiled {when, decision, reason, freeze, stop} for one rule text, or None."""
    key = _hash(text)
    if key in _cache:
        return _cache[key]
    compiled = _from_override(text)
    if compiled is None:
        compiled = _from_parser(text)
    if compiled is None:
        compiled = await _ask_llm(text)
    if compiled is not None:
        _cache[key] = compiled
    return compiled


def _task_for(text: str) -> asyncio.Task:
    """One shared compile per text: precompile and compile_ruleset await the same task."""
    key = _hash(text)
    task = _tasks.get(key)
    stale = task is not None and task.get_loop() is not asyncio.get_running_loop()
    if task is None or stale or (task.done() and (task.cancelled() or task.exception() or task.result() is None)):
        task = asyncio.ensure_future(compile_text(text))
        _tasks[key] = task
    return task


# ----------------------------------------------------------------------------
# public API (CONTRACTS §11)
# ----------------------------------------------------------------------------

def _usable(ruleset_json: Any) -> bool:
    return isinstance(ruleset_json, dict) and isinstance(ruleset_json.get("rules", []), list)


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile a ruleset JSON into a CompiledRuleset. Never raises."""
    try:
        return await _compile_ruleset(ruleset_json)
    except Exception:
        logger.exception("compile_ruleset crashed")
        rj = ruleset_json if isinstance(ruleset_json, dict) else {}
        default = rj.get("default") if isinstance(rj.get("default"), dict) else {}
        return CompiledRuleset(str(rj.get("version", "")), default.get("decision", "APPROVE"),
                               default.get("reason", "NONE"), [], ok=False)


async def _compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    if not _usable(ruleset_json):
        return CompiledRuleset("", "APPROVE", "NONE", [], ok=False)
    default = ruleset_json.get("default") or {}
    default_decision = default.get("decision", "APPROVE")
    default_reason = default.get("reason", "NONE")
    rules = [r for r in ruleset_json.get("rules") or [] if isinstance(r, dict)]

    texts = [r.get("text") if isinstance(r.get("text"), str) else "" for r in rules]
    tasks = {t: _task_for(t) for t in set(texts) if t}
    if tasks:
        # shield: a task that misses the budget keeps running and fills the cache
        await asyncio.wait([asyncio.shield(t) for t in tasks.values()], timeout=COMPILE_BUDGET_S)

    compiled: list[CompiledRule] = []
    for rule, text in zip(rules, texts):
        task = tasks.get(text)
        result = None
        if task is not None and task.done() and not task.cancelled() and task.exception() is None:
            result = task.result()
        late = result is None and task is not None and not task.done()
        if result is None:
            logger.error("rule %r compiled to never-match%s", rule.get("id"),
                         " for now (compile still running)" if late else "")
            result = {"when": NEVER, "decision": default_decision, "reason": default_reason,
                      "freeze": False, "stop": False}
        compiled.append(CompiledRule(
            id=rule.get("id", ""),
            priority=rule.get("priority", 0),
            enabled=rule.get("enabled", True),
            when=result["when"],
            decision=result["decision"],
            reason=result["reason"],
            freeze=result["freeze"],
            stop=result["stop"],
            text=text,
        ))
        if late:
            task.add_done_callback(lambda t, placeholder=compiled[-1]: _late_swap(t, placeholder))

    return CompiledRuleset(str(ruleset_json.get("version", "")), default_decision, default_reason, compiled, ok=True)


def _late_swap(task: asyncio.Task, placeholder: CompiledRule) -> None:
    """A compile that missed the budget finished: install it in place.

    Each session's live ruleset holds this very CompiledRule object, so every
    session using that ruleset sees the real rule from its next event on.
    Answers already given (and their stored duplicates) do not change.
    """
    try:
        if task.cancelled() or task.exception() is not None:
            return
        result = task.result()
        if result is None:
            return
        placeholder.when = result["when"]
        placeholder.decision = result["decision"]
        placeholder.reason = result["reason"]
        placeholder.freeze = result["freeze"]
        placeholder.stop = result["stop"]
        logger.warning("late compile installed for rule %r", placeholder.id)
    except Exception:
        logger.exception("late compile swap failed")


def precompile(ruleset_json: dict) -> None:
    """Start compiling every rule text in the background (fire-and-forget)."""
    try:
        if not _usable(ruleset_json):
            return
        asyncio.get_running_loop()
        for rule in ruleset_json.get("rules") or []:
            if isinstance(rule, dict) and isinstance(rule.get("text"), str) and rule["text"]:
                _task_for(rule["text"])
    except Exception:
        logger.exception("precompile failed")
