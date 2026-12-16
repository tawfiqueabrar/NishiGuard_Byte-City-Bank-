"""Deterministic rule parser: the known cases must compile exactly, instantly."""

import json
from pathlib import Path

import pytest

from app.rules.parser import ParseError, parse_rule

CASES = json.loads((Path(__file__).parent / "compiler_cases.json").read_text(encoding="utf-8"))


def _norm(d: dict) -> str:
    """Canonical JSON text, so the comparison is type-strict (in Python, True == 1).

    Any unknown.* name means the same thing: a missing fact.
    """
    import re
    return re.sub(r'"unknown\.[^"]*"', '"unknown"', json.dumps(d, sort_keys=True))


@pytest.mark.parametrize("case", CASES, ids=[str(i) for i in range(len(CASES))])
def test_known_cases(case):
    exp = case["expected"]
    exp = {"when": exp["when"], "decision": exp["decision"], "reason": exp["reason"],
           "freeze": exp.get("freeze", False), "stop": exp["stop"]}
    assert _norm(parse_rule(case["text"])) == _norm(exp)


L = lambda f, o, v: {"fact": f, "op": o, "value": v}  # noqa: E731

PARAPHRASES = [
    ("Hold it for the analysts as a social engineering scam when the amount is 20000 Taka or more, and keep checking the rest.",
     L("event.amount", "gte", 20000)),
    ("If the card made 2 or more card payments in the 30 minutes before this one, hold it as card testing and keep checking the rest.",
     L("f.card_30m", "gte", 2)),
    ("If the device made 2 or more transfers or MFS cash-outs of 10000 Taka or more in the 60 minutes before this event, decline it as mule activity and keep checking the rest.",
     L("f.dev_big_60m", "gte", 2)),
    ("If the same device had 3 or more failed logins in the 30 minutes before this event, hold it as an account takeover and keep checking the rest.",
     L("f.dev_fail_30m", "gte", 3)),
    ("If the customer failed to log in 2 or more times in the 30 minutes before this event, hold it as an account takeover and keep checking the rest.",
     L("f.failed_logins_30m", "gte", 2)),
    ("If the hour in Dhaka is one of 0, 1, 2 or 3 and the amount is at least 25000 Taka, hold it as an account takeover and keep checking the rest.",
     {"all": [L("txn.hour", "in", [0, 1, 2, 3]), L("event.amount", "gte", 25000)]}),
    ("If the customer's latest SIM swap was 30 minutes ago or less and either the customer's latest device change was 30 minutes ago or less or the customer's latest password reset was 30 minutes ago or less, decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"all": [L("f.mins_since_sim_swap", "lte", 30),
              {"any": [L("f.mins_since_device_change", "lte", 30), L("f.mins_since_reset", "lte", 30)]}]}),
    ("If all of these are true: the amount is at least 10000, the payee's bank is \"Eastern Bank\", and the memo is missing or null, decline it as a social engineering scam, freeze the account, and don't check any further rules.",
     {"all": [L("event.amount", "gte", 10000), L("event.counterparty.bank", "eq", "Eastern Bank"),
              L("event.memo", "is_missing", None)]}),
]


@pytest.mark.parametrize("text,when", PARAPHRASES)
def test_paraphrases(text, when):
    assert parse_rule(text)["when"] == when


@pytest.mark.parametrize("text", [
    "Hold it as a social engineering scam and keep checking the rest.",  # no condition
    "If the amount is 5000 or more, hold it and keep checking the rest.",  # no reason said
    "If the frobnication index is 7 or more, hold it as mule activity and keep checking the rest.",
])
def test_declines_when_unsure(text):
    with pytest.raises(ParseError):
        parse_rule(text)


def test_number_one_trap_is_not_a_boolean():
    # Rule Language §1.4: "whether the payee is new equals the number 1" never matches.
    for text in [
        "Approve it with no fraud reason and keep checking the rest if whether the payee is new equals the number 1.",
        "If whether the payee is new equals the number 1, hold it as a social engineering scam and keep checking the rest.",
    ]:
        when = parse_rule(text)["when"]
        assert json.dumps(when) == json.dumps(L("counterparty.is_new", "eq", 1))

