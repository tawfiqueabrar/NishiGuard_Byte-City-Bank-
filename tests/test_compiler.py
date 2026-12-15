"""Compiler tests: validator, cache / overrides / LLM path (fake LLM), live accuracy (pytest -m live)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from app.rules import compiler, llm
from app.rules.keywords import KEYWORDS
from app.rules.overrides import OVERRIDES

CASES = json.loads((Path(__file__).with_name("compiler_cases.json")).read_text(encoding="utf-8"))
NIGHT0_TEXT = next(iter(OVERRIDES))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(compiler, "_cache", {})
    monkeypatch.setattr(compiler, "_tasks", {})
    monkeypatch.delenv("NO_OVERRIDES", raising=False)
    # These tests exercise the LLM path; the deterministic parser has its own
    # tests (tests/test_parser.py) and is switched off here.
    monkeypatch.setenv("NO_PARSER", "1")


def canon(cond):
    """Canonical JSON of a condition, child order inside all/any ignored."""
    def norm(c):
        if isinstance(c, dict):
            for k in ("all", "any"):
                if k in c and isinstance(c[k], list):
                    return {k: sorted((norm(x) for x in c[k]), key=lambda x: json.dumps(x, sort_keys=True))}
            if "not" in c:
                return {"not": norm(c["not"])}
            return {"fact": c.get("fact"), "op": c.get("op"), "value": c.get("value")}
        return c
    return json.dumps(norm(cond), sort_keys=True, ensure_ascii=False)


def same(a: dict, b: dict) -> bool:
    return (canon(a["when"]) == canon(b["when"])
            and all(a[k] == b[k] for k in ("decision", "reason", "freeze", "stop")))


class FakeLLM:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    async def __call__(self, system, user):
        self.calls.append(user)
        await asyncio.sleep(0.01)
        a = self.answers.pop(0) if self.answers else {}
        if isinstance(a, Exception):
            raise a
        return a


def use_fake(monkeypatch, answers):
    fake = FakeLLM(answers)
    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "complete_json", fake)
    return fake


def ruleset(*texts):
    return {"version": "R-T", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R-{i}", "priority": i, "enabled": True, "text": t} for i, t in enumerate(texts)]}


# ----------------------------------------------------------------------------
# cases file + validator
# ----------------------------------------------------------------------------

def test_cases_file_has_enough_cases():
    assert len(CASES) >= 30


@pytest.mark.parametrize("case", CASES, ids=[c["text"][:40] for c in CASES])
def test_every_expected_answer_passes_the_validator(case):
    assert compiler.validate(case["expected"], case["text"]) == []


GOOD = {"when": {"fact": "f.out_count_10m", "op": "gte", "value": 1}, "decision": "HOLD",
        "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}
TEXT = "If the account made 1 or more payments, hold it."


@pytest.mark.parametrize("patch,needle", [
    ({"decision": "BLOCK"}, "decision"),
    ({"reason": "FRAUD"}, "reason"),
    ({"freeze": True}, "freeze can only be true with DECLINE"),
    ({"stop": "no"}, "stop"),
    ({"when": {"fact": "f.out_count_45m", "op": "gte", "value": 1}}, "not in the keyword table"),
    ({"when": {"fact": "f.out_count_10m", "op": "between", "value": 1}}, "op"),
    ({"when": {"fact": "f.out_count_10m", "op": "gte", "value": True}}, "integer"),
    ({"when": {"fact": "f.out_count_10m", "op": "gte", "value": 2}}, "number 2"),
    ({"when": {"fact": "event.memo", "op": "in", "value": "x"}}, "list"),
    ({"when": {"fact": "event.memo", "op": "contains_any", "value": [1]}}, "strings"),
    ({"when": {"fact": "event.memo", "op": "eq", "value": "Lottery"}}, "string 'Lottery'"),
    ({"when": {"fact": "event.memo", "op": "eq", "value": ["a"]}}, "single value"),
    ({"when": {"all": [{"any": [{"not": {"all": [{"any": [{"not": GOOD["when"]}]}]}}]}]}}, "deeper than 5"),
    ({"when": "f.out_count_10m >= 1"}, "object"),
])
def test_validator_rejects(patch, needle):
    errors = compiler.validate({**GOOD, **patch}, TEXT)
    assert errors and any(needle in e for e in errors), errors


def test_validator_accepts_unknown_facts_enums_and_good_answer():
    assert compiler.validate(GOOD, TEXT) == []
    ok = {**GOOD, "when": {"all": [{"fact": "unknown.risk_score", "op": "gt", "value": 1},
                                   {"fact": "event.rail", "op": "eq", "value": "RTGS"},
                                   {"fact": "event.customer.age_band", "op": "eq", "value": "60+"},
                                   {"fact": "event.memo", "op": "is_missing", "value": None}]}}
    assert compiler.validate(ok, TEXT) == []


def test_normalize_accepts_then_shape():
    obj = compiler.normalize({"when": {"all": []}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": False})
    assert obj["decision"] == "HOLD" and obj["freeze"] is False


def test_system_prompt_lists_every_keyword():
    prompt = compiler.system_prompt()
    assert "{{KEYWORDS}}" not in prompt
    assert all(name in prompt for name in KEYWORDS)


def test_extract_json_from_prose():
    assert llm.extract_json('Sure:\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    with pytest.raises(llm.LLMError):
        llm.extract_json("no json here")


# ----------------------------------------------------------------------------
# lookup order, retry, fallback, budget
# ----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_overrides_used_without_llm(monkeypatch):
    fake = use_fake(monkeypatch, [])
    rs = await compiler.compile_ruleset(ruleset(NIGHT0_TEXT))
    assert rs.ok and rs.rules[0].decision == OVERRIDES[NIGHT0_TEXT]["decision"]
    assert rs.rules[0].id == "R-0" and rs.rules[0].priority == 0 and rs.rules[0].enabled is True
    assert fake.calls == []


@pytest.mark.asyncio
async def test_no_overrides_env_goes_to_llm(monkeypatch):
    monkeypatch.setenv("NO_OVERRIDES", "1")
    fake = use_fake(monkeypatch, [CASES[0]["expected"]])
    rs = await compiler.compile_ruleset(ruleset(CASES[0]["text"]))
    assert len(fake.calls) == 1 and same(rs.rules[0].__dict__, CASES[0]["expected"])


@pytest.mark.asyncio
async def test_cache_means_one_llm_call(monkeypatch):
    case = CASES[3]
    fake = use_fake(monkeypatch, [case["expected"]])
    await compiler.compile_ruleset(ruleset(case["text"]))
    rs = await compiler.compile_ruleset(ruleset(case["text"], case["text"]))
    assert len(fake.calls) == 1 and rs.rules[1].when == case["expected"]["when"]


@pytest.mark.asyncio
async def test_precompile_shares_the_task(monkeypatch):
    case = CASES[4]
    fake = use_fake(monkeypatch, [case["expected"]])
    compiler.precompile(ruleset(case["text"]))
    rs = await compiler.compile_ruleset(ruleset(case["text"]))
    assert len(fake.calls) == 1 and same(rs.rules[0].__dict__, case["expected"])


@pytest.mark.asyncio
async def test_invalid_answer_retried_once_with_errors(monkeypatch):
    case = CASES[3]
    bad = {**case["expected"], "decision": "BLOCK"}
    fake = use_fake(monkeypatch, [bad, case["expected"]])
    rs = await compiler.compile_ruleset(ruleset(case["text"]))
    assert len(fake.calls) == 2 and "invalid" in fake.calls[1]
    assert rs.rules[0].decision == "HOLD"


@pytest.mark.asyncio
async def test_twice_invalid_compiles_to_never_match(monkeypatch):
    case = CASES[3]
    bad = {**case["expected"], "reason": "WHATEVER"}
    use_fake(monkeypatch, [bad, bad])
    rs = await compiler.compile_ruleset(ruleset(case["text"]))
    assert rs.ok is True and rs.rules[0].when == {"any": []}
    assert compiler._cache == {}  # a failure is not cached; a later ruleset may retry


@pytest.mark.asyncio
async def test_llm_errors_fall_back(monkeypatch):
    use_fake(monkeypatch, [llm.LLMError("timeout"), llm.LLMError("timeout")])
    rs = await compiler.compile_ruleset(ruleset("some unknown rule text"))
    assert rs.ok and rs.rules[0].when == {"any": []}


@pytest.mark.asyncio
async def test_no_key_never_crashes(monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: False)
    rs = await compiler.compile_ruleset(ruleset("some unknown rule text", NIGHT0_TEXT))
    assert rs.ok and rs.rules[0].when == {"any": []} and rs.rules[1].when == OVERRIDES[NIGHT0_TEXT]["when"]


@pytest.mark.asyncio
async def test_budget_is_respected(monkeypatch):
    monkeypatch.setattr(compiler, "COMPILE_BUDGET_S", 0.2)
    monkeypatch.setattr(llm, "configured", lambda: True)

    async def slow(system, user):
        await asyncio.sleep(2)
        return {}

    monkeypatch.setattr(llm, "complete_json", slow)
    t0 = time.monotonic()
    rs = await compiler.compile_ruleset(ruleset("slow rule"))
    assert time.monotonic() - t0 < 0.5 and rs.ok and rs.rules[0].when == {"any": []}


@pytest.mark.asyncio
async def test_six_rules_compile_in_parallel(monkeypatch):
    cases = CASES[3:9]
    by_text = {c["text"]: c["expected"] for c in cases}

    async def answer(system, user):
        await asyncio.sleep(0.3)
        text = user.split("Text: ", 1)[1].split("\nJSON:", 1)[0]
        return by_text[text]

    monkeypatch.setattr(llm, "configured", lambda: True)
    monkeypatch.setattr(llm, "complete_json", answer)
    t0 = time.monotonic()
    rs = await compiler.compile_ruleset(ruleset(*by_text))
    assert time.monotonic() - t0 < 1.0
    assert all(same(r.__dict__, by_text[r.text]) for r in rs.rules)


@pytest.mark.asyncio
async def test_unusable_json_is_not_ok():
    assert (await compiler.compile_ruleset("nope")).ok is False
    assert (await compiler.compile_ruleset({"rules": "x"})).ok is False


# ----------------------------------------------------------------------------
# live accuracy: pytest -m live -q -s
# ----------------------------------------------------------------------------

@pytest.mark.live
@pytest.mark.asyncio
@pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set")
async def test_live_accuracy(monkeypatch, request):
    if "live" not in (request.config.getoption("-m") or ""):
        pytest.skip("live LLM test: run with pytest -m live")
    monkeypatch.setenv("NO_OVERRIDES", "1")
    monkeypatch.setattr(compiler, "COMPILE_BUDGET_S", 30.0)
    sem = asyncio.Semaphore(int(os.environ.get("LIVE_CONCURRENCY", "4")))

    async def one(case):
        async with sem:
            t0 = time.monotonic()
            got = await compiler.compile_text(case["text"])
            return case, got, time.monotonic() - t0

    results = await asyncio.gather(*(one(c) for c in CASES))
    failures = [(c, g) for c, g, _ in results if g is None or not same(g, c["expected"])]
    times = sorted(t for _, _, t in results)
    acc = 1 - len(failures) / len(CASES)
    print(f"\nLIVE ACCURACY {acc:.1%} ({len(CASES) - len(failures)}/{len(CASES)}); "
          f"latency median {times[len(times) // 2]:.2f}s max {times[-1]:.2f}s")
    for c, g in failures:
        print("FAIL:", c["text"][:90], "\n  expected", json.dumps(c["expected"], ensure_ascii=False),
              "\n  got     ", json.dumps(g, ensure_ascii=False))
    assert acc >= 0.90


@pytest.mark.asyncio
async def test_late_compile_is_swapped_into_the_live_ruleset(monkeypatch):
    case = CASES[3]
    monkeypatch.setattr(compiler, "COMPILE_BUDGET_S", 0.05)
    monkeypatch.setattr(llm, "configured", lambda: True)

    async def slow(system, user):
        await asyncio.sleep(0.3)
        return case["expected"]

    monkeypatch.setattr(llm, "complete_json", slow)
    rs = await compiler.compile_ruleset(ruleset(case["text"]))
    assert rs.rules[0].when == {"any": []}           # missed the budget: never matches for now
    await asyncio.sleep(0.5)
    assert same(rs.rules[0].__dict__, case["expected"])  # the same object now holds the real rule


@pytest.mark.asyncio
async def test_fallback_model_and_reasoning_effort_only_on_primary(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_PROVIDER", "openai_compatible")
    monkeypatch.setenv("LLM_MODEL", "primary")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fallback")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "none")
    calls = []

    async def fake(system, user, model, extra, timeout):
        calls.append((model, extra))
        if model == "primary":
            raise llm.LLMError("HTTP 503: overloaded")
        return {"ok": True}

    monkeypatch.setattr(llm, "_openai_compatible", fake)
    assert await llm.complete_json("s", "u") == {"ok": True}
    assert calls == [("primary", {"reasoning_effort": "none"}), ("fallback", {})]
