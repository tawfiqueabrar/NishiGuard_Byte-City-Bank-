"""Rule compilation — Part 5 stub.

Part 1 behaviour:
  * a rule whose text is a key of `app.rules.overrides.OVERRIDES` uses that
    hand-compiled form,
  * every other rule compiles to `when={"any": []}` (never matches),
  * `compile_ruleset` never raises.

Part 5 replaces this with the LLM compiler and keeps the overrides lookup as
a first-level cache.
"""

from __future__ import annotations

from app.rules.types import CompiledRule, CompiledRuleset

try:  # Part 2 creates this module; until then there are no overrides.
    from app.rules.overrides import OVERRIDES
except ImportError:  # pragma: no cover - depends on another part landing
    OVERRIDES = {}


async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset:
    """Compile a ruleset JSON into a `CompiledRuleset`. Never raises."""
    try:
        return _compile(ruleset_json)
    except Exception:  # pragma: no cover - defensive, the contract says never raise
        return CompiledRuleset(
            version=str(ruleset_json.get("version", "")) if isinstance(ruleset_json, dict) else "",
            default_decision="APPROVE",
            default_reason="NONE",
            rules=[],
            ok=False,
        )


def _compile(ruleset_json: dict) -> CompiledRuleset:
    version = ruleset_json.get("version", "")
    default = ruleset_json.get("default") or {}
    default_decision = default.get("decision", "APPROVE")
    default_reason = default.get("reason", "NONE")

    compiled: list[CompiledRule] = []
    for rule in ruleset_json.get("rules") or []:
        text = rule.get("text", "")
        override = OVERRIDES.get(text)
        if override is not None:
            compiled.append(
                CompiledRule(
                    id=rule.get("id", override.get("id", "")),
                    priority=rule.get("priority", override.get("priority", 0)),
                    enabled=rule.get("enabled", override.get("enabled", True)),
                    when=override.get("when", {"any": []}),
                    decision=override.get("decision", default_decision),
                    reason=override.get("reason", default_reason),
                    freeze=override.get("freeze", False),
                    stop=override.get("stop", False),
                    text=text,
                )
            )
            continue
        compiled.append(
            CompiledRule(
                id=rule.get("id", ""),
                priority=rule.get("priority", 0),
                enabled=rule.get("enabled", True),
                when={"any": []},  # never matches
                decision=default_decision,
                reason=default_reason,
                freeze=False,
                stop=False,
                text=text,
            )
        )

    return CompiledRuleset(
        version=version,
        default_decision=default_decision,
        default_reason=default_reason,
        rules=compiled,
        ok=True,
    )


def precompile(ruleset_json: dict) -> None:
    """Fire-and-forget warm-up of the compiler cache. Does nothing in Part 1."""
    return None
