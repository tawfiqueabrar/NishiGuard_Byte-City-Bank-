"""Evaluator tests: operators, missing values, strict types, rule walking."""

from __future__ import annotations

import pytest

from app.rules.evaluator import combine, evaluate, facts_read, run_rules
from app.rules.types import CompiledRule, CompiledRuleset

FACTS = {
    "n": 10,
    "zero": 0,
    "big": 2**40,
    "t": True,
    "f": False,
    "s": "Dhaka",
    "empty": "",
    "memo": "Invest BONUS now",
    "cafe_nfc": "café",
    "none": None,
}


def get(name):
    return FACTS.get(name)


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


CASES = [
    # eq / neq
    ("eq int", leaf("n", "eq", 10), True),
    ("eq int differs", leaf("n", "eq", 11), False),
    ("eq str exact", leaf("s", "eq", "Dhaka"), True),
    ("eq str case-sensitive", leaf("s", "eq", "dhaka"), False),
    ("eq str no trim", leaf("s", "eq", "Dhaka "), False),
    ("eq bool", leaf("t", "eq", True), True),
    ("eq bool vs int 1", leaf("t", "eq", 1), False),
    ("eq int 1 vs bool", {"fact": "one", "op": "eq", "value": True}, False),
    ("eq zero vs false", leaf("zero", "eq", False), False),
    ("eq str vs int", leaf("s", "eq", 10), False),
    ("eq big int", leaf("big", "eq", 2**40), True),
    ("neq int", leaf("n", "neq", 11), True),
    ("neq same", leaf("n", "neq", 10), False),
    ("neq type mismatch is false", leaf("n", "neq", "10"), False),
    ("neq bool vs int is false", leaf("t", "neq", 0), False),
    ("neq missing is false", leaf("missing", "neq", 1), False),
    ("eq missing is false", leaf("missing", "eq", None), False),
    ("eq null fact is false", leaf("none", "eq", None), False),
    # gt / gte / lt / lte
    ("gt", leaf("n", "gt", 9), True),
    ("gt equal", leaf("n", "gt", 10), False),
    ("gte equal", leaf("n", "gte", 10), True),
    ("lt", leaf("n", "lt", 11), True),
    ("lte equal", leaf("n", "lte", 10), True),
    ("lte less", leaf("n", "lte", 9), False),
    ("gt big", leaf("big", "gt", 2**39), True),
    ("gt bool fact is false", leaf("t", "gt", 0), False),
    ("gte bool value is false", leaf("n", "gte", False), False),
    ("lt str fact is false", leaf("s", "lt", 100), False),
    ("gt missing is false", leaf("missing", "gt", 0), False),
    ("lt str value is false", leaf("n", "lt", "100"), False),
    # in / not_in
    ("in hit", leaf("s", "in", ["Rajshahi", "Dhaka"]), True),
    ("in miss", leaf("s", "in", ["Rajshahi"]), False),
    ("in empty", leaf("s", "in", []), False),
    ("not_in empty", leaf("s", "not_in", []), True),
    ("not_in hit", leaf("s", "not_in", ["Dhaka"]), False),
    ("not_in miss", leaf("s", "not_in", ["Khulna"]), True),
    ("in type-different element", leaf("n", "in", ["10", True]), False),
    ("not_in type-different elements", leaf("n", "not_in", ["10"]), True),
    ("in bool not 1", leaf("t", "in", [1]), False),
    ("in int not true", leaf("n", "in", [True, 10]), True),
    ("not_in missing is false", leaf("missing", "not_in", [1]), False),
    ("in missing is false", leaf("missing", "in", [None]), False),
    ("in non-list value", leaf("s", "in", "Dhaka"), False),
    # contains_any
    ("contains_any case folded", leaf("memo", "contains_any", ["bonus"]), True),
    ("contains_any upper element", leaf("memo", "contains_any", ["INVEST"]), True),
    ("contains_any none", leaf("memo", "contains_any", ["lottery"]), False),
    ("contains_any empty list", leaf("memo", "contains_any", []), False),
    ("contains_any empty string element", leaf("memo", "contains_any", [""]), True),
    ("contains_any empty string on empty fact", leaf("empty", "contains_any", [""]), True),
    ("contains_any NFD element vs NFC fact", leaf("cafe_nfc", "contains_any", ["CAFÉ"]), True),
    ("contains_any non-string fact", leaf("n", "contains_any", ["1"]), False),
    ("contains_any missing", leaf("missing", "contains_any", [""]), False),
    ("contains_any ignores non-string elements", leaf("memo", "contains_any", [1, None, "now"]), True),
    ("contains_any only non-strings", leaf("memo", "contains_any", [1]), False),
    # is_missing
    ("is_missing absent", leaf("missing", "is_missing"), True),
    ("is_missing null", leaf("none", "is_missing"), True),
    ("is_missing present", leaf("zero", "is_missing"), False),
    ("is_missing false bool present", leaf("f", "is_missing"), False),
    ("is_missing empty string present", leaf("empty", "is_missing"), False),
    # boolean structure
    ("all empty", {"all": []}, True),
    ("any empty", {"any": []}, False),
    ("not all empty", {"not": {"all": []}}, False),
    ("not of missing neq is true", {"not": leaf("missing", "neq", 1)}, True),
    ("not of missing not_in is true", {"not": leaf("missing", "not_in", [1])}, True),
    ("all both true", {"all": [leaf("n", "eq", 10), leaf("t", "eq", True)]}, True),
    ("all one false", {"all": [leaf("n", "eq", 10), leaf("t", "eq", False)]}, False),
    ("any one true", {"any": [leaf("n", "eq", 1), leaf("t", "eq", True)]}, True),
    ("nested 5 levels",
     {"all": [{"any": [{"not": {"all": [{"any": [leaf("n", "eq", 1)]}]}}]}]}, True),
    # unexpected shapes never raise
    ("unknown op", leaf("n", "between", [1, 20]), False),
    ("not a dict", ["n"], False),
    ("all not a list", {"all": "x"}, False),
    ("empty dict", {}, False),
    ("non-string fact name", {"fact": 3, "op": "eq", "value": 3}, False),
]


@pytest.mark.parametrize("cond,expected", [(c, e) for _, c, e in CASES], ids=[n for n, _, _ in CASES])
def test_evaluate(cond, expected):
    assert evaluate(cond, lambda n: {"one": 1, **FACTS}.get(n)) is expected


def test_getter_raising_counts_as_missing():
    def boom(name):
        raise RuntimeError(name)

    assert evaluate(leaf("x", "eq", 1), boom) is False
    assert evaluate(leaf("x", "is_missing"), boom) is True


# ----------------------------------------------------------------------------
# rulesets
# ----------------------------------------------------------------------------

def rule(id, priority, when, decision="HOLD", reason="ACCOUNT_TAKEOVER", freeze=False, stop=False, enabled=True):
    return CompiledRule(id, priority, enabled, when, decision, reason, freeze, stop)


def rs(*rules, default=("APPROVE", "NONE")):
    return CompiledRuleset("R-T", default[0], default[1], list(rules))


TRUE = {"all": []}
FALSE = {"any": []}


def test_no_match_gives_default():
    r = run_rules(rs(rule("A", 1, FALSE), default=("HOLD", "MULE_ACTIVITY")), get)
    assert (r.decision, r.reason_codes, r.matched_rules, r.freeze) == ("HOLD", ["MULE_ACTIVITY"], [], False)


def test_empty_ruleset_gives_default():
    r = run_rules(rs(), get)
    assert (r.decision, r.reason_codes, r.matched_rules) == ("APPROVE", ["NONE"], [])


def test_priority_order_and_tie_broken_by_id():
    r = run_rules(rs(rule("B", 5, TRUE), rule("Z", 1, TRUE), rule("A", 5, TRUE), rule("a", 5, TRUE)), get)
    assert r.matched_rules == ["Z", "A", "B", "a"]  # codepoint order: uppercase before lowercase


def test_stop_rule_that_matches_ends_walk():
    r = run_rules(rs(rule("A", 1, TRUE, stop=True), rule("B", 2, TRUE, decision="DECLINE")), get)
    assert r.matched_rules == ["A"] and r.decision == "HOLD"


def test_stop_rule_that_does_not_match_has_no_effect():
    r = run_rules(rs(rule("A", 1, FALSE, stop=True), rule("B", 2, TRUE)), get)
    assert r.matched_rules == ["B"]


def test_disabled_rules_are_skipped():
    r = run_rules(rs(rule("A", 1, TRUE, decision="DECLINE", enabled=False), rule("B", 2, FALSE)), get)
    assert r.matched_rules == [] and r.decision == "APPROVE"


def test_most_severe_decision_and_reason_order():
    r = run_rules(rs(
        rule("A", 1, TRUE, decision="HOLD", reason="MULE_ACTIVITY"),
        rule("B", 2, TRUE, decision="DECLINE", reason="ACCOUNT_TAKEOVER"),
        rule("C", 3, TRUE, decision="APPROVE", reason="MULE_ACTIVITY"),
    ), get)
    assert r.decision == "DECLINE"
    assert r.reason_codes == ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"]
    assert r.matched_rules == ["A", "B", "C"]


def test_none_reason_dropped_when_real_reason_exists():
    r = run_rules(rs(rule("A", 1, TRUE, decision="APPROVE", reason="NONE"), rule("B", 2, TRUE, reason="CARD_TESTING")), get)
    assert r.reason_codes == ["CARD_TESTING"]


def test_only_none_reasons_give_none():
    r = run_rules(rs(rule("A", 1, TRUE, decision="APPROVE", reason="NONE")), get)
    assert r.decision == "APPROVE" and r.reason_codes == ["NONE"] and r.matched_rules == ["A"]


def test_freeze_only_from_matched_decline_rule():
    hold_freeze = rule("A", 1, TRUE, decision="HOLD", freeze=True)
    assert run_rules(rs(hold_freeze), get).freeze is False
    decline_freeze = rule("B", 2, TRUE, decision="DECLINE", freeze=True)
    assert run_rules(rs(hold_freeze, decline_freeze), get).freeze is True
    assert run_rules(rs(rule("C", 1, FALSE, decision="DECLINE", freeze=True)), get).freeze is False


def test_combine_directly():
    r = combine([], ("DECLINE", "CARD_TESTING"))
    assert (r.decision, r.reason_codes) == ("DECLINE", ["CARD_TESTING"])


def test_facts_read_order_dedupe_and_filters():
    r1 = rule("R1", 10, {"all": [
        leaf("f.mins_since_sim_swap", "lte", 60),
        leaf("counterparty.is_new", "eq", True),
        {"any": [leaf("event.amount", "gte", 50000), leaf("f.out_count_10m", "gte", 1)]},
    ]})
    r2 = rule("R2", 20, {"all": [leaf("f.failed_logins_45m", "gte", 2), leaf("f.mins_since_sim_swap", "lte", 60)]})
    off = rule("R0", 1, {"not": leaf("account.frozen", "eq", True)}, enabled=False)
    assert facts_read(rs(r2, off, r1)) == [
        "f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m", "f.failed_logins_45m",
    ]


def test_facts_read_includes_facts_of_rules_after_a_stop():
    # facts lists what enabled rules READ, independent of whether the walk reached them
    ruleset = rs(rule("A", 1, leaf("x.a", "eq", 1), stop=True), rule("B", 2, {"not": leaf("x.b", "is_missing")}))
    assert facts_read(ruleset) == ["x.a", "x.b"]
