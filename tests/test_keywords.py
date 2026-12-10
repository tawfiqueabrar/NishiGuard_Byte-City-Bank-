"""Tests for the keyword catalogue and the hand-compiled Night-0 overrides."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.rules.compiler import compile_ruleset
from app.rules.keywords import KEYWORDS, OUTCOME_WORDS, Keyword, is_known
from app.rules.overrides import OVERRIDES

DOCS = Path(__file__).resolve().parents[1] / "docs"
NIGHT_0 = json.loads((DOCS / "Night_Watch_Night_0.json").read_text())


def night0_rule_texts() -> list[str]:
    """The exact text of every rule in Night 0."""
    texts = []
    for delivery in NIGHT_0["deliveries"]:
        event = delivery["event"]
        if event["type"] == "SESSION_START":
            texts += [r["text"] for r in event["config"]["rules"]["rules"]]
        elif event["type"] == "RULES_UPDATE":
            texts += [r["text"] for r in event["rules"]["rules"]]
    return texts


def facts_of(condition) -> list[str]:
    """Every fact name read by a compiled condition."""
    if not isinstance(condition, dict):
        return []
    if "fact" in condition:
        return [condition["fact"]]
    out: list[str] = []
    for key in ("all", "any"):
        for sub in condition.get(key) or []:
            out += facts_of(sub)
    if "not" in condition:
        out += facts_of(condition["not"])
    return out


# --------------------------------------------------------------------------
# the catalogue
# --------------------------------------------------------------------------

def test_keyword_table_is_not_empty():
    assert len(KEYWORDS) > 0


def test_every_keyword_has_the_right_shape():
    for name, keyword in KEYWORDS.items():
        assert keyword.name == name
        assert keyword.kind in {"event", "builtin", "feature"}
        assert keyword.type in {"int", "bool", "str", "date", "any"}
        assert keyword.description.strip()
        assert isinstance(keyword, Keyword)


def test_the_three_kinds_are_all_present():
    kinds = {k.kind for k in KEYWORDS.values()}
    assert kinds == {"event", "builtin", "feature"}


def test_is_known_accepts_a_known_keyword():
    assert is_known("f.out_count_10m") is True
    assert is_known("event.amount") is True
    assert is_known("counterparty.is_new") is True


def test_is_known_rejects_an_unknown_keyword():
    assert is_known("f.does_not_exist") is False
    assert is_known("event.nope") is False
    assert is_known("") is False


def test_builtin_facts_are_present():
    for name in (
        "account.balance",
        "txn.hour",
        "txn.geo_is_home",
        "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new",
        "counterparty.first_seen_days",
        "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add",
    ):
        assert is_known(name), name
        assert KEYWORDS[name].kind == "builtin"


def test_event_fields_are_present():
    for name in (
        "event.type",
        "event.amount",
        "event.account_id",
        "event.customer.id",
        "event.customer.segment",
        "event.customer.age_band",
        "event.customer.account_age_days",
        "event.customer.last_active_days",
        "event.customer.avg_monthly_out",
        "event.customer.home_geo",
        "event.geo",
        "event.device_id",
        "event.rail",
        "event.memo",
        "event.counterparty.account_id",
        "event.counterparty.bank",
        "event.counterparty.name",
        "event.counterparty.first_seen",
        "event.agent_id",
        "event.card_id",
        "event.merchant.id",
        "event.merchant.category",
        "event.merchant.country",
        "event.entry_mode",
        "event.biller_category",
        "event.source",
        "event.source_country",
        "event.success",
        "event.old_device_id",
        "event.new_device_id",
        "event.method",
        "event.beneficiary.account_id",
        "event.beneficiary.bank",
        "event.beneficiary.name",
        "event.ref_seq",
        "event.verdict",
    ):
        assert is_known(name), name
        assert KEYWORDS[name].kind == "event"


# --------------------------------------------------------------------------
# the expanded feature templates
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "name",
    [f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)],
)
def test_failed_logins_template_is_expanded(name):
    assert is_known(name)
    assert KEYWORDS[name].kind == "feature"


@pytest.mark.parametrize(
    "name",
    [f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)],
)
def test_out_count_template_is_expanded(name):
    assert is_known(name)
    assert KEYWORDS[name].kind == "feature"


@pytest.mark.parametrize(
    "name",
    [f"f.out_sum_{n}m" for n in (15, 30, 60, 90)],
)
def test_out_sum_template_is_expanded(name):
    assert is_known(name)
    assert KEYWORDS[name].kind == "feature"


def test_the_lookalike_features_are_separate_keywords():
    # f.failed_25m is NOT f.failed_logins_25m, and there is no f.failed_logins_25m.
    assert is_known("f.failed_25m")
    assert not is_known("f.failed_logins_25m")
    # f.out_cnt_60m is not one of the f.out_count_Nm family.
    assert is_known("f.out_cnt_60m")
    assert not is_known("f.out_cnt_10m")
    # f.out_sum_30m_inc is its own keyword, next to f.out_sum_30m.
    assert is_known("f.out_sum_30m")
    assert is_known("f.out_sum_30m_inc")


def test_every_feature_in_the_plan_table_exists():
    """Every f.* row of the plan's feature table is a keyword."""
    plan = (DOCS / "NIGHT_WATCH_PLAN.md").read_text()
    import re

    names = set()
    for match in re.finditer(r"\|\s*(f\.[a-z0-9_{},]+)\s*\|", plan):
        raw = match.group(1)
        if "{" in raw:
            base = raw.split("{")[0]
            values = raw[raw.index("{") + 1:raw.index("}")]
            suffix = raw[raw.index("}") + 1:]
            names.update(base + value + suffix for value in values.split(","))
        else:
            names.add(raw)
    assert names, "no feature names found in the plan"
    missing = sorted(name for name in names if not is_known(name))
    assert missing == []


def test_no_feature_beyond_the_plan_table_exists():
    """The catalogue has exactly the plan's features, no invented ones."""
    plan = (DOCS / "NIGHT_WATCH_PLAN.md").read_text()
    import re

    names = set()
    for match in re.finditer(r"\|\s*(f\.[a-z0-9_{},]+)\s*\|", plan):
        raw = match.group(1)
        if "{" in raw:
            base = raw.split("{")[0]
            values = raw[raw.index("{") + 1:raw.index("}")]
            suffix = raw[raw.index("}") + 1:]
            names.update(base + value + suffix for value in values.split(","))
        else:
            names.add(raw)
    extra = sorted(name for name in KEYWORDS if name.startswith("f.") and name not in names)
    assert extra == []


# --------------------------------------------------------------------------
# outcome words
# --------------------------------------------------------------------------

def test_outcome_words_cover_the_decisions():
    for decision in ("approve", "hold", "decline"):
        assert decision in OUTCOME_WORDS["decision"]


def test_outcome_words_cover_the_reasons():
    for reason in (
        "account takeover",
        "mule activity",
        "social engineering scam",
        "card testing",
        "dormant reactivation",
        "no fraud reason",
    ):
        assert reason in OUTCOME_WORDS["reason"]


def test_outcome_words_cover_freeze_and_stop():
    assert "freeze the account" in OUTCOME_WORDS["freeze"]
    assert "don't check any further rules" in OUTCOME_WORDS["stop"]
    assert "keep checking the rest" in OUTCOME_WORDS["continue"]


# --------------------------------------------------------------------------
# the overrides
# --------------------------------------------------------------------------

def test_overrides_cover_every_night_0_rule():
    texts = night0_rule_texts()
    assert len(texts) == 3
    for text in texts:
        assert text in OVERRIDES, text[:60]


def test_overrides_have_the_right_shape():
    for text, compiled in OVERRIDES.items():
        assert set(compiled) == {"when", "decision", "reason", "freeze", "stop"}
        assert compiled["decision"] in {"APPROVE", "HOLD", "DECLINE"}
        assert isinstance(compiled["freeze"], bool)
        assert isinstance(compiled["stop"], bool)
        assert compiled["reason"]


def test_every_fact_of_every_override_is_a_known_keyword():
    for text, compiled in OVERRIDES.items():
        for fact in facts_of(compiled["when"]):
            assert is_known(fact), f"{fact!r} (in {text[:40]}...)"


def test_the_two_r_ato_02_rules_compile_to_the_same_condition():
    texts = night0_rule_texts()
    # R-ATO-02 is the rule that declines; R-ATO-03 is the one that holds.
    ato02 = [OVERRIDES[t]["when"] for t in texts if OVERRIDES[t]["decision"] == "DECLINE"]
    assert len(ato02) == 2
    # Both wordings of R-ATO-02 share one compiled form.
    assert ato02[0] == ato02[1]


def test_the_ato_03_override_is_a_hold_that_keeps_checking():
    text = [t for t in night0_rule_texts() if "failed to log in" in t][0]
    compiled = OVERRIDES[text]
    assert compiled["decision"] == "HOLD"
    assert compiled["reason"] == "ACCOUNT_TAKEOVER"
    assert compiled["stop"] is False
    assert compiled["freeze"] is False


def test_the_ato_02_override_declines_and_freezes():
    text = [t for t in night0_rule_texts() if "account takeover and freeze" in t][0]
    compiled = OVERRIDES[text]
    assert compiled["decision"] == "DECLINE"
    assert compiled["reason"] == "ACCOUNT_TAKEOVER"
    assert compiled["freeze"] is True
    assert compiled["stop"] is True


# --------------------------------------------------------------------------
# the compiler uses the overrides
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_compiler_uses_the_overrides():
    ruleset = NIGHT_0["deliveries"][4]["event"]["rules"]
    compiled = await compile_ruleset(ruleset)
    assert compiled.version == "R-2"
    assert compiled.ok is True
    assert len(compiled.rules) == 2
    for rule in compiled.rules:
        assert rule.when != {"any": []}, f"{rule.id} was not compiled from the override"


@pytest.mark.asyncio
async def test_an_unknown_rule_text_compiles_to_never_matching():
    ruleset = {
        "version": "X-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-1", "priority": 1, "enabled": True, "text": "Something nobody wrote."}],
    }
    compiled = await compile_ruleset(ruleset)
    assert compiled.rules[0].when == {"any": []}
