"""Deterministic English -> rule compiler (Rule Language §1.7 conventions).

Why: the LLM compiler is too slow / rate-limited to answer inside the request
budget, so a new rule text compiled to "never match" for the first events
after every SESSION_START / RULES_UPDATE. This parser compiles instantly and
deterministically. It is conservative: when it is not sure (an unknown phrase,
an unused number or quoted value, an ambiguous feature) it raises ParseError
and the caller falls back to the LLM.

    parse_rule(text) -> {"when", "decision", "reason", "freeze", "stop"}
"""

from __future__ import annotations

import re
from typing import Any

from app.features import SPECS


class ParseError(Exception):
    """The text could not be compiled with confidence."""


# ----------------------------------------------------------------------------
# outcome
# ----------------------------------------------------------------------------

_REASONS = [
    (r"account take-?over", "ACCOUNT_TAKEOVER"),
    (r"mule activity", "MULE_ACTIVITY"),
    (r"social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    (r"card testing", "CARD_TESTING"),
    (r"dormant reactivation", "DORMANT_REACTIVATION"),
    (r"no fraud reason", "NONE"),
]

_DECISION_RE = re.compile(r"\b(approv|hold|held|declin)\w*", re.I)
_DECISION_SPAN = re.compile(
    r"(?:\bthen\s+)?\b(?:approv|hold|held|declin)\w*"
    r"(?:\s+(?:it|this one|this|the event|the payment|the transaction|the transfer))?"
    r"(?:\s+for\s+(?:the\s+)?analysts?(?:\s+to\s+review)?)?", re.I)
_REASON_SPAN = re.compile(
    r"(?:\b(?:as|with|for|under)\s+)?(?:an?\s+)?(?:" + "|".join(p for p, _ in _REASONS) + r")", re.I)
_FREEZE_RE = re.compile(r"\bfreez\w*\s+(?:the|their|this|its|that)\s+account", re.I)
_FREEZE_SPAN = re.compile(r"(?:,?\s*\band\s+|,\s*)?(?:also\s+)?" + _FREEZE_RE.pattern, re.I)
_STOP_TRUE = re.compile(r"(?:don'?t|do not|never)\s+check\s+any\s+(?:further|more|other)\s+rules?", re.I)
_STOP_FALSE = re.compile(r"keep\s+checking\s+the\s+rest(?:\s+of\s+the\s+rules)?", re.I)
_STOP_SPAN = re.compile(
    r"(?:\.?\s*once\s+(?:that|it|this)\s+(?:matches|happens|is\s+the\s+case),?\s*)?"
    r"(?:,?\s*\band\s+|,\s*)?(?:then\s+)?(?:" + _STOP_TRUE.pattern + "|" + _STOP_FALSE.pattern + ")", re.I)


def _outcome(text: str) -> tuple[dict, str]:
    decisions = {m.group(1).lower() for m in _DECISION_RE.finditer(text)}
    decisions = {"hold" if d == "held" else d for d in decisions}
    if len(decisions) != 1:
        raise ParseError(f"decision words: {decisions}")
    decision = {"approv": "APPROVE", "hold": "HOLD", "declin": "DECLINE"}[decisions.pop()]

    reasons = {code for pat, code in _REASONS if re.search(pat, text, re.I)}
    if len(reasons) != 1:
        raise ParseError(f"reasons: {reasons}")
    reason = reasons.pop()

    freeze = bool(_FREEZE_RE.search(text))
    st, sf = bool(_STOP_TRUE.search(text)), bool(_STOP_FALSE.search(text))
    if st == sf:
        raise ParseError("stop flag not said exactly once")
    if freeze and decision != "DECLINE":
        raise ParseError("freeze on a non-DECLINE rule")

    rest = text
    for span in (_STOP_SPAN, _FREEZE_SPAN, _REASON_SPAN, _DECISION_SPAN):
        rest, n = span.subn(" ", rest, count=1)
        if span is _DECISION_SPAN and n != 1:
            raise ParseError("decision span not found")
    return {"decision": decision, "reason": reason, "freeze": freeze, "stop": st}, rest


# ----------------------------------------------------------------------------
# protection of quoted values, parentheses and phrases containing and/or
# ----------------------------------------------------------------------------

class _Ctx:
    def __init__(self) -> None:
        self.quotes: list[str] = []
        self.parens: list[str] = []
        self.lists: list[list] = []
        self.used_quotes: set[int] = set()
        self.used_numbers: list[int] = []


_QUOTE_RE = re.compile(r'"([^"]*)"')
_TYPE_NOUN = (r"(?:outgoing payments?|transfers?|mfs cash-?outs?|cash-?outs?|card payments?|"
              r"bill payments?|logins?|log-ins?|sim swaps?|device changes?|password resets?)")
_TYPE_JOIN = re.compile(rf"\b{_TYPE_NOUN}(?:(?:\s*,\s*(?:or\s+|and\s+)?|\s+(?:or|and)\s+){_TYPE_NOUN})+", re.I)
_Q = r"qq\d+qq"
_ENUM_WORD = (r"(?:npsb|beftn|rtgs|internal|student|salaried|business|elderly|expat_family|general|online|pos|"
              r"fraud|legit|18-25|26-35|36-45|46-59|60\+)")


def _protect(s: str, ctx: _Ctx) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')

    def q(m: re.Match) -> str:
        ctx.quotes.append(m.group(1))
        return f" qq{len(ctx.quotes) - 1}qq "
    s = _QUOTE_RE.sub(q, s)
    if '"' in s:
        raise ParseError("unbalanced quotes")

    def p(m: re.Match) -> str:
        ctx.parens.append(m.group(1))
        return f" pp{len(ctx.parens) - 1}pp "
    s = re.sub(r"\(([^()]*)\)", p, s)
    s = s.lower()
    s = re.sub(r"\s+", " ", s)
    # phrases whose and/or must never split a condition
    s = re.sub(r"\bor (more|less|null|fewer|greater|higher|lower|above|below|later|earlier)\b", r"or_\1", s)
    s = re.sub(r"\bmissing or_null\b", "missing_or_null", s)
    s = _TYPE_JOIN.sub(lambda m: re.sub(r"\b(or|and)\b", r"\1_t", m.group(0)), s)
    s = re.sub(r"\bboth ends(?: of the window)?(?: are)? included\b", " ", s)
    # parentheticals with commas inside a leaf
    s = re.sub(r",?\s*\b(?:with|and)\s+(?:this|the current)(?:\s+\w+)?\s+(?:one\s+)?(?:also\s+)?counting\b,?", " withcur ", s)
    s = re.sub(r",?\s*\b(?:where|with|and)\s+(?:this|the current)(?:\s+\w+)?\s+(?:one\s+)?(?:also\s+)?counts\b,?", " withcur ", s)
    s = re.sub(r",?\s*\bincluding\s+(?:this|the current)(?:\s+(?:one|event|transfer|payment|cash-out|login))?\b,?", " withcur ", s)
    s = re.sub(r",?\s*\b(?:where|with|and)\s+(?:this|the current)(?:\s+\w+)?\s+(?:one\s+)?(?:does not|doesn't|not)\s+count(?:ing)?\b,?", " nocur ", s)
    s = re.sub(r",?\s*\b(?:not counting|excluding)\s+(?:this|the current)(?:\s+(?:one|event|transfer|payment|cash-out|login))?\b,?", " nocur ", s)
    s = re.sub(r"\bcontains? any of (?:these|the following|these words|these values)?\s*,?\s*ignoring case\s*,?\s*:?", " containsany ", s)
    s = re.sub(r"\bignoring case\b,?", " ", s)
    # lists of values: qq0qq, qq1qq and qq2qq -> one list token
    def lst(m: re.Match) -> str:
        items = re.findall(rf"{_Q}|-?\d+", m.group(0))
        ctx.lists.append(items)
        return f" ll{len(ctx.lists) - 1}ll "
    s = re.sub(rf"{_Q}(?:\s*,\s*(?:and\s+|or\s+)?{_Q}|\s+(?:and|or)\s+{_Q})+", lst, s)

    def lst_words(m: re.Match) -> str:
        items = re.findall(rf"-?\d+|{_ENUM_WORD}", m.group(2))
        ctx.lists.append(items)
        return f"{m.group(1)} ll{len(ctx.lists) - 1}ll "
    item = rf"(?:-?\d+|{_ENUM_WORD})"
    s = re.sub(rf"(\b(?:one|none) of(?: these| the following| the values)?:?)\s*({item}(?:\s*,\s*(?:or\s+|and\s+)?{item}|\s+(?:or|and)\s+{item})+)\b", lst_words, s)
    return re.sub(r"\s+", " ", s).strip()


# ----------------------------------------------------------------------------
# condition structure
# ----------------------------------------------------------------------------

_LEAD = re.compile(r"^(?:[,.;:]\s*|and\s+|then\s+|if\s+|when\s+|whenever\s+|only\s+if\s+|also\s+|"
                   r"on top of (?:both of )?(?:those|that|these|this|them)(?: two)?,?\s*|"
                   r"in addition,?\s*|as well as\s+)+")
_TRAIL = re.compile(r"(?:[\s,.;:]|\band\b|\bthen\b)+$")
_NUMWORD = r"(?:two|three|four|five|six|seven|eight|\d+)"


def _clean(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = _LEAD.sub("", s.strip())
        s = _TRAIL.sub("", s).strip()
    return s


def _split(s: str, conj: str, commas: bool) -> list[str]:
    """Split at depth-0 `conj` (and/or), respecting both...and / either...or scopes."""
    tokens = re.findall(r"[^\s,;]+|[,;]", s)
    parts: list[list[str]] = [[]]
    stack: list[str] = []
    for i, tok in enumerate(tokens):
        if tok == "both":
            stack.append("and")
        elif tok == "either":
            stack.append("or")
        elif tok in ("and", "or"):
            if stack and stack[-1] == tok:
                stack.pop()
            elif not stack and tok == conj:
                parts.append([])
                continue
        elif tok in (",", ";") and commas and not stack:
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt not in ("and", "or"):
                parts.append([])
            continue
        parts[-1].append(tok)
    out = [_clean(" ".join(p).replace(" ,", ",")) for p in parts]
    return [p for p in out if p]


def _group_intro(s: str) -> tuple[str, str] | None:
    m = re.match(r"^([^:]{0,80}?):\s*(.+)$", s)
    if not m:
        return None
    head, body = m.group(1).strip(), m.group(2)
    if re.search(r"\b(?:one of|none of|containsany|is|equals)\s*$", head):
        return None
    if re.search(rf"\b(?:any|at least one|either)\b|\bone of (?:these|the following)\b", head):
        return "any", body
    if re.search(rf"\b(?:all|both|every|each)\b|\b{_NUMWORD} things\b|\bthe following\b", head):
        return "all", body
    return None


def _cond(s: str, ctx: _Ctx, depth: int = 0) -> dict:
    if depth > 8:
        raise ParseError("too deep")
    s = _clean(s)
    if not s:
        raise ParseError("empty condition")
    if re.fullmatch(r"(?:all of )?an empty list of conditions(?: are| is)? (?:met|true)(?:, which is always true)?", s) \
            or re.fullmatch(r"all of an empty list of conditions.*always true", s):
        return {"all": []}
    if re.fullmatch(r"(?:any(?: one)?|at least one) of an empty list of conditions.*", s):
        return {"any": []}
    m = re.match(r"^it(?: is|'s) not the case that\s+(.+)$", s)
    if m:
        return {"not": _cond(m.group(1), ctx, depth + 1)}
    g = _group_intro(s)
    if g:
        kind, body = g
        kids = _split(body, "and" if kind == "all" else "or", commas=True)
        return {kind: [_cond(k, ctx, depth + 1) for k in kids]}
    m = re.match(r"^both\s+(.+)$", s)
    if m:
        kids = _split(m.group(1), "and", commas=False)
        if len(kids) == 2:
            return {"all": [_cond(k, ctx, depth + 1) for k in kids]}
    m = re.match(r"^either\s+(.+)$", s)
    if m:
        kids = _split(m.group(1), "or", commas=False)
        if len(kids) >= 2:
            return {"any": [_cond(k, ctx, depth + 1) for k in kids]}
    ands = _split(s, "and", commas=False)
    if len(ands) > 1:
        return {"all": [_cond(k, ctx, depth + 1) for k in ands]}
    ors = _split(s, "or", commas=False)
    if len(ors) > 1:
        return {"any": [_cond(k, ctx, depth + 1) for k in ors]}
    return _leaf(s, ctx)


# ----------------------------------------------------------------------------
# leaves
# ----------------------------------------------------------------------------

_SEGMENTS = {"elderly": "ELDERLY", "student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
             "expat famil": "EXPAT_FAMILY", "expat_family": "EXPAT_FAMILY", "general": "GENERAL"}
_RAILS = {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"}
_ENTRY = {"online": "ONLINE", "pos": "POS", "point of sale": "POS", "point-of-sale": "POS"}
_VERDICT = {"fraud": "FRAUD", "legit": "LEGIT"}
_TYPES_WORDS = [("mfs cash-out", "MFS_CASHOUT"), ("mfs cashout", "MFS_CASHOUT"), ("cash-out", "MFS_CASHOUT"),
                ("card payment", "CARD_TXN"), ("bill payment", "BILL_PAY"), ("transfer", "TRANSFER"),
                ("salary credit", "SALARY_CREDIT"), ("remittance", "REMITTANCE_IN")]
_ENUMS = {"event.rail": _RAILS, "event.customer.segment": _SEGMENTS, "event.entry_mode": _ENTRY,
          "event.verdict": _VERDICT}

_WINDOW_RE = re.compile(
    r"\b(?:in|within|during|over|from)?\s*the\s+(?:last\s+|past\s+)?(\d+)\s+minutes?\s+(?:before|preceding|up to|leading up to)\s+"
    r"(?:this|the current|it|now)(?:\s+(?:one|event|payment|transaction|transfer|cash-out|login|card payment))?")
_WINDOW_RE2 = re.compile(r"\b(?:in|within|during|over)\s+the\s+(?:last|past)\s+(\d+)\s+minutes\b")


def _value_token(tok: str, ctx: _Ctx) -> Any:
    tok = tok.strip()
    m = re.fullmatch(r"(?:the string\s+)?qq(\d+)qq", tok)
    if m:
        i = int(m.group(1))
        ctx.used_quotes.add(i)
        return ctx.quotes[i]
    m = re.fullmatch(r"(?:the number\s+)?(-?\d+)(?:\s+(?:taka|minutes?|days?|percent|times))?", tok)
    if m:
        ctx.used_numbers.append(int(m.group(1)))
        return int(m.group(1))
    if tok in ("true", "the boolean true"):
        return True
    if tok in ("false", "the boolean false"):
        return False
    if tok == "null":
        return None
    raise ParseError(f"value {tok!r}")


def _list_value(tok: str, ctx: _Ctx, fact_hint: str | None) -> list:
    tok = tok.strip().rstrip(",. ")
    m = re.fullmatch(r"ll(\d+)ll", tok)
    items = ctx.lists[int(m.group(1))] if m else [t for t in re.split(r"\s*,\s*|\s+(?:or|and)\s+", tok) if t]
    out = []
    for it in items:
        try:
            out.append(_value_token(it, ctx))
        except ParseError:
            out.append(("word", it))
    return out


def _enum_resolve(fact: str, values: list) -> list:
    table = _ENUMS.get(fact)
    res = []
    for v in values:
        if isinstance(v, tuple):
            word = v[1].replace("_", " ").strip()
            hit = None
            if table:
                for k, code in table.items():
                    if word == k or word.rstrip("s") == k or word.replace(" ", "_").upper() == code:
                        hit = code
            if fact == "event.customer.age_band" and re.fullmatch(r"\d{2}(?:-\d{2}|\+)", word):
                hit = word
            if hit is None:
                raise ParseError(f"word value {word!r} for {fact}")
            res.append(hit)
        else:
            res.append(v)
    return res


def _leaf(s: str, ctx: _Ctx) -> dict:
    raw = s
    # restore protected phrases for leaf parsing
    s = s.replace("or_null", "or null").replace("missing_or null", "missing or null")
    s = re.sub(r"\bor_(\w+)", r"or \1", s)
    s = re.sub(r"\b(or|and)_t\b", r"\1", s)
    s = re.sub(r"pp(\d+)pp", lambda m: "(" + ctx.parens[int(m.group(1))].lower() + ")", s)
    s = _clean(s)

    # --- empty value lists
    m = re.search(r"\b(?:is\s+)?(one|none) of an empty list(?: of values)?(?:, which is (?:never|always) true)?", s)
    if m:
        subj = s[:m.start()]
        fact = _fact(subj, ctx, {})
        return {"fact": fact, "op": "in" if m.group(1) == "one" else "not_in", "value": []}
    m = re.search(r"\bcontains? any of an empty list.*$", s)
    if m:
        return {"fact": _fact(s[:m.start()], ctx, {}), "op": "contains_any", "value": []}

    # --- window and feature modifiers
    info: dict[str, Any] = {}
    wm = _WINDOW_RE.search(s) or _WINDOW_RE2.search(s)
    if wm:
        info["window"] = int(wm.group(1))
        ctx.used_numbers.append(info["window"])
        s = s[:wm.start()] + " " + s[wm.end():]
    if "withcur" in s:
        info["inc"] = True
        s = s.replace("withcur", " ")
    if "nocur" in s:
        info["inc"] = False
        s = s.replace("nocur", " ")
    if re.search(r"\b(?:the current|this) (?:one|event|transfer|payment|cash-out) (?:also )?counts?\b|\balso counting\b", s):
        info["inc"] = True
    for thr, lab, pat in ((100, "small", r"(?:of|with an amount of|whose amount is|with amounts? of|amounting to)\s+(?:no more than|at most)?\s*100\b(?:\s+taka)?(?:\s+or less)?"),
                          (10000, "big", r"(?:of|with an amount of|whose amount is|with amounts? of|amounting to)\s+(?:at least)?\s*10000\b(?:\s+taka)?(?:\s+or more)?")):
        if "window" in info:
            fm = re.search(pat, s)
            if fm:
                info["filter"] = lab
                ctx.used_numbers.append(thr)
                s = s[:fm.start()] + " " + s[fm.end():]
    s = re.sub(r"\s+", " ", s).strip()

    # --- is_missing
    m = re.search(r"\b(?:is|are)?\s*(?:missing or null|missing|null)\s*$", s)
    if m and ("missing" in m.group(0) or re.search(r"\bis null\s*$", s)):
        return {"fact": _fact(s[:m.start()], ctx, info), "op": "is_missing", "value": None}

    # --- contains_any
    m = re.search(r"\b(?:containsany|contains? any of(?: these| the following)?:?)\s*(.+)$", s)
    if m:
        vals = _list_value(m.group(1), ctx, None)
        if not all(isinstance(v, str) for v in vals):
            raise ParseError("contains_any needs strings")
        return {"fact": _fact(s[:m.start()], ctx, info), "op": "contains_any", "value": vals}

    # --- in / not_in
    m = re.search(r"\b(?:is|are|was)?\s*(?:a value that is\s+)?(one|none|any) of(?: these| the following| the values)?\s*:?\s*(.+)$", s)
    if m and not re.search(r"\b(?:different|number)\b", m.group(2)):
        subj = s[:m.start()]
        subj = re.sub(r"\b(?:that|which)\s*$", "", subj.strip())
        fact = _fact(subj, ctx, info)
        vals = _enum_resolve(fact, _list_value(m.group(2), ctx, fact))
        return {"fact": fact, "op": "not_in" if m.group(1) == "none" else "in", "value": vals}

    # --- age band words
    m = re.search(r"\baged\s+(\d+)\s+(?:or more|or older|and over|and above|\+)", s) or re.search(r"\baged\s+(?:at least\s+)?(60)\b", s)
    if m and m.group(1) == "60":
        ctx.used_numbers.append(60)
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    m = re.search(r"\baged\s+(\d{2})\s*(?:-|to|through)\s*(\d{2})\b", s)
    if m:
        ctx.used_numbers.extend([int(m.group(1)), int(m.group(2))])
        return {"fact": "event.customer.age_band", "op": "eq", "value": f"{m.group(1)}-{m.group(2)}"}

    # --- neq
    m = re.search(r"\b(?:is not equal to|is something other than|is anything other than|is other than|something other than|does not equal|not equal to)\s+(.+)$", s)
    if m:
        subj = s[:m.start()]
        if re.search(r"\bhome\b", m.group(1)) and not re.search(r"qq\d+qq", m.group(1)):
            return {"fact": "txn.geo_is_home", "op": "eq", "value": False}
        fact = _fact(subj, ctx, info)
        return {"fact": fact, "op": "neq", "value": _scalar(m.group(1), fact, ctx)}

    # --- numeric comparisons
    m = re.search(r"\b(at least|no less than|no more than|at most|not more than|more than|greater than|less than|fewer than)\s+(?:the number\s+)?(-?\d+)\b", s)
    op = None
    if m:
        op = {"at least": "gte", "no less than": "gte", "no more than": "lte", "at most": "lte", "not more than": "lte",
              "more than": "gt", "greater than": "gt", "less than": "lt", "fewer than": "lt"}[m.group(1)]
        num = int(m.group(2))
        subj = s[:m.start()] + " " + s[m.end():]
    else:
        m = re.search(r"(-?\d+)((?:\s+[a-z'%-]+){0,4}?)\s+or (more|less|greater|fewer|higher|lower|above|below|later|earlier)\b", s)
        if m:
            op = "gte" if m.group(3) in ("more", "greater", "higher", "above", "later") else "lte"
            num = int(m.group(1))
            subj = s[:m.start()] + " " + m.group(2) + " " + s[m.end():]
    if op is not None:
        ctx.used_numbers.append(num)
        subj = re.sub(r"\s+", " ", subj)
        return {"fact": _fact(subj, ctx, info), "op": op, "value": num}

    # --- eq with an explicit value
    # An explicit operator wins over a plain "is": in "whether the payee is new equals
    # the number 1" the value is "the number 1", not "new equals the number 1".
    _eq_value = r"\s+((?:the (?:number|string)\s+)?(?:qq\d+qq|-?\d+)|true|false|null|[a-z][\w+ -]{0,30})\s*$"
    m = (re.search(r"\b(?:is exactly|is equal to|equals|equal to|=)" + _eq_value, s)
         or re.search(r"\b(?:is|was|are)" + _eq_value, s))
    if m:
        subj = s[:m.start()]
        val_txt = m.group(1)
        if re.fullmatch(r"\s*(?:it|this|this one|the event|the payment|the transaction|the transfer)\s*", subj):
            pass
        elif not re.search(r"\bhome\b", val_txt) and not re.search(r"\b(?:new|fraudster)\b", val_txt):
            mark = (len(ctx.used_numbers), set(ctx.used_quotes))
            try:
                fact = _fact(subj, ctx, info)
                return {"fact": fact, "op": "eq", "value": _scalar(val_txt, fact, ctx)}
            except ParseError:
                del ctx.used_numbers[mark[0]:]
                ctx.used_quotes = mark[1]

    # --- implicit boolean / enum statements
    return _implicit(s, ctx, info)


def _scalar(txt: str, fact: str, ctx: _Ctx) -> Any:
    txt = txt.strip().rstrip(",.")
    try:
        return _value_token(txt, ctx)
    except ParseError:
        words = re.sub(r"^(?:an?|the)\s+", "", txt)
        return _enum_resolve(fact, [("word", words)])[0]


def _implicit(s: str, ctx: _Ctx, info: dict) -> dict:
    neg = bool(re.search(r"\b(?:not|isn't|wasn't|other than)\b", s))
    if re.search(r"\bpayee\b", s) and re.search(r"\b(?:never (?:been )?paid|not paid .*before|new payee|payee (?:is|was) new|first time)\b", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"\bpayee\b", s) and re.search(r"\b(?:already paid|paid (?:\w+ )?before)\b", s):
        return {"fact": "counterparty.is_new", "op": "eq", "value": False}
    if re.search(r"\bconfirmed\b", s) and re.search(r"\bfraud", s):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": not neg}
    if re.search(r"\bhome\b", s) and re.search(r"\b(?:geo|city|district|place|location|made|where|area)\b", s):
        return {"fact": "txn.geo_is_home", "op": "eq", "value": not neg}
    for word, code in _RAILS.items():
        if re.search(rf"\b(?:by|via|over|on|through|using|rail is|rail of)\s+(?:the\s+)?{word}\b", s) or re.search(rf"\ban? {word} transfer\b", s):
            return {"fact": "event.rail", "op": "eq", "value": code}
    for word, code in _ENTRY.items():
        if re.search(rf"\b{re.escape(word)}\b", s) and re.search(r"\bcard\b|\bpayment\b|\bmade\b|\bused\b", s):
            return {"fact": "event.entry_mode", "op": "eq", "value": code}
    if re.search(r"\bcustomer\b|\bsegment\b", s):
        for word, code in _SEGMENTS.items():
            if re.search(rf"\b{word}", s):
                return {"fact": "event.customer.segment", "op": "eq", "value": code}
    m = re.fullmatch(r"(?:it|this|the event)(?: is|'s) an? (.+)", s)
    if m:
        for word, code in _TYPES_WORDS:
            if m.group(1).startswith(word):
                return {"fact": "event.type", "op": "eq", "value": code}
    raise ParseError(f"cannot read condition {s!r}")


# ----------------------------------------------------------------------------
# subject -> keyword
# ----------------------------------------------------------------------------

_FILTER_LABEL = {
    "f.dev_fail_30m": "failed", "f.failed_25m": "failed", "f.mins_since_fail": "failed",
    **{f"f.failed_logins_{n}m": "failed" for n in (20, 30, 45, 60)},
    "f.mins_since_login": "succeeded", "f.small_card_10m": "small", "f.dev_big_60m": "big",
    "f.out_new_sum_90m": "newpayee",
}
_KEY_WORDS = [("device_id", r"\bdevice\b"), ("card_id", r"\bcard\b"), ("counterparty.account_id", r"\bpayee\b"),
              ("customer.id", r"\bcustomer\b"), ("account_id", r"\baccount\b")]


def _types(s: str) -> frozenset:
    if re.search(r"outgoing payments?", s):
        return frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
    t = set()
    if re.search(r"\btransfers?\b|\bsent (?:money|transfers)\b|\bsent to\b", s):
        t.add("TRANSFER")
    if re.search(r"cash-?outs?\b|\bcash out\b", s):
        t.add("MFS_CASHOUT")
    if re.search(r"\bcard payments?\b|\bcard's payments\b|\bpayments? (?:with|on|of|by) (?:the|this|that) (?:same )?card\b|\bcard (?:made|was used)\b|\bcharges?\b", s):
        t.add("CARD_TXN")
    if re.search(r"\bbill(?: payment)?s?\b", s):
        t.add("BILL_PAY")
    if re.search(r"\blog(?:ged)?[ -]?ins?\b|\blog in\b|\blogin\b", s):
        t.add("LOGIN")
    if re.search(r"\bsim\b", s):
        t.add("SIM_SWAP")
    if re.search(r"\bdevice change|\bchanged? (?:\w+ )?device|\bnew device\b|\bthat change\b", s):
        t.add("DEVICE_CHANGE")
    if re.search(r"\bpassword\b|\breset\b", s):
        t.add("PASSWORD_RESET")
    return frozenset(t)


def _feature(s: str, info: dict) -> str | None:
    """Resolve a history feature from its description, or None if not one."""
    window = info.get("window")
    types = _types(s)
    if re.search(r"\bdifferent\b|\bdistinct\b", s):
        agg = "distinct"
    elif re.search(r"\b(?:sum|total)\b", s):
        agg = "sum"
    elif re.search(r"\b(?:largest|biggest|highest|maximum|max|greatest)\b", s):
        agg = "max"
    elif re.search(r"\bmemo\b|\bmethod\b", s) or (re.search(r"\bnew device\b", s) and not re.search(r"\bago\b|\bminutes\b", s)):
        agg = "last_value"
    elif re.search(r"\bago\b|\bminutes since\b|\bminutes (?:have )?passed\b|\bsince\b", s):
        agg = "mins_since"
    elif window is not None or re.search(r"\btimes\b|\bnumber of\b|\bcount\b|\bmade\b|\bhad\b", s):
        agg = "count"
    else:
        return None
    if agg in ("last_value",) and not re.search(r"\b(?:latest|last|most recent|previous|earlier|that)\b", s):
        return None
    if agg == "mins_since" and not types:
        return None
    if not types and agg != "distinct":
        return None

    value_path = None
    if agg == "distinct":
        dm = re.search(r"\bdifferent (\w+)", s) or re.search(r"\bdistinct (\w+)", s)
        noun = dm.group(1) if dm else ""
        value_path = {"agents": "agent_id", "agent": "agent_id", "accounts": "account_id", "senders": "account_id",
                      "payers": "account_id", "customers": "customer.id", "people": "customer.id",
                      "devices": "device_id"}.get(noun)
        if value_path is None:
            raise ParseError(f"distinct of {noun!r}")
        if value_path == "account_id" and not types:
            types = frozenset({"TRANSFER"})
        if value_path == "agent_id" and not types:
            types = frozenset({"MFS_CASHOUT"})
    elif agg == "last_value":
        value_path = "memo" if "memo" in s else "method" if "method" in s else "new_device_id"
        if value_path == "method":
            types = frozenset({"PASSWORD_RESET"})
        if value_path == "new_device_id":
            types = frozenset({"DEVICE_CHANGE"})
        if value_path == "memo":
            types = types & frozenset({"TRANSFER", "MFS_CASHOUT"})
    elif agg == "mins_since" and len(types) > 1 and len(types) != 4:
        # e.g. "the customer's latest password reset ... that reset was ... ago"
        if "PASSWORD_RESET" in types:
            types = frozenset({"PASSWORD_RESET"})
        elif "DEVICE_CHANGE" in types:
            types = frozenset({"DEVICE_CHANGE"})

    flt = info.get("filter")
    if flt is None:
        if re.search(r"\bfail", s):
            flt = "failed"
        elif re.search(r"\bsuccess", s):
            flt = "succeeded"
        elif agg == "sum" and re.search(r"\bnever (?:been )?paid\b|\bnew payees?\b|\bnot paid\b", s):
            flt = "newpayee"

    def base(name: str, spec) -> bool:
        return (spec.agg == agg and spec.types == types and _FILTER_LABEL.get(name) == flt
                and (value_path is None or spec.value_path == value_path))

    family = {n: sp for n, sp in SPECS.items() if base(n, sp)}
    if not family:
        raise ParseError(f"no feature for agg={agg} types={sorted(types)} filter={flt}")
    cands = {n: sp for n, sp in family.items() if sp.window_min == window}
    if "inc" in info:
        cands = {n: sp for n, sp in cands.items() if sp.include_current == info["inc"]}
    if len(cands) > 1:
        for key, pat in _KEY_WORDS:
            keyed = {n: sp for n, sp in cands.items() if sp.key == key}
            if keyed and re.search(pat, re.sub(r"\bdifferent \w+", "", s)):
                cands = keyed
                break
    if len(cands) > 1:
        # unspecified "current counts": the variant where it does not count is the plain reading
        plain = {n: sp for n, sp in cands.items() if not sp.include_current}
        if len(plain) == 1 and "inc" not in info:
            cands = plain
    if len(cands) == 1:
        return next(iter(cands))
    if not cands:
        # a window or variant the table does not define: the fact is missing
        return f"unknown.{agg}_{'_'.join(sorted(t.lower() for t in types))}_{window}m"
    raise ParseError(f"ambiguous feature: {sorted(cands)}")


_FIELDS = [
    (r"\bpercent\b|%|\bper ?cent\b", "txn.amount_pct_of_monthly_avg"),
    (r"\blast active\b|\binactive\b", "event.customer.last_active_days"),
    (r"\baccount age\b|\baccount (?:was )?opened\b|\bopened\b|\baccount is \w* ?days old\b", "event.customer.account_age_days"),
    (r"\baverage monthly\b", "event.customer.avg_monthly_out"),
    (r"\bbalance\b", "account.balance"),
    (r"\bhour\b|\bo'clock\b", "txn.hour"),
    (r"\bmerchant'?s? country\b|\bcountry of the merchant\b", "event.merchant.country"),
    (r"\bmerchant'?s? category\b|\bmerchant sells\b|\bcategory of the merchant\b|\bkind of merchant\b", "event.merchant.category"),
    (r"\bmerchant\b", "event.merchant.id"),
    (r"\bbiller\b|\bkind of bill\b|\bbill category\b|\bbill'?s? category\b|\bcategory of the bill\b", "event.biller_category"),
    (r"\bsource country\b|\bremittance came from\b|\bcountry the remittance\b|\bcame from\b", "event.source_country"),
    (r"\bsalary\b.*\b(?:paid by|source|payer)\b|\bwho paid the salary\b|\bsalary source\b", "event.source"),
    (r"\bentry mode\b|\bhow the card was used\b", "event.entry_mode"),
    (r"\brail\b", "event.rail"),
    (r"\bage band\b|\bage group\b|\bage bracket\b", "event.customer.age_band"),
    (r"\bsegment\b", "event.customer.segment"),
    (r"\bmemo\b", "event.memo"),
    (r"\bagent\b", "event.agent_id"),
    (r"\bpayee'?s? bank\b|\bbank of the payee\b", "event.counterparty.bank"),
    (r"\bpayee'?s? name\b|\bname of the payee\b", "event.counterparty.name"),
    (r"\bpayee'?s? account\b|\bpayee account\b|\baccount of the payee\b", "event.counterparty.account_id"),
    (r"\bbeneficiary'?s? bank\b", "event.beneficiary.bank"),
    (r"\bbeneficiary'?s? name\b", "event.beneficiary.name"),
    (r"\bbeneficiary'?s? account\b", "event.beneficiary.account_id"),
    (r"\bcard\b", "event.card_id"),
    (r"\bhome (?:geo|city|district|place|area)\b|\busual (?:city|district|place)\b", "event.customer.home_geo"),
    (r"\bgeo\b|\bcity\b|\bdistrict\b|\bplace\b|\blocation\b|\bmade (?:in|from)\b", "event.geo"),
    (r"\bdevice\b", "event.device_id"),
    (r"\bamount\b", "event.amount"),
    (r"\bevent type\b|\btype of (?:the )?event\b|\bkind of event\b", "event.type"),
    (r"\bcustomer(?:'s)? id\b|\bcustomer identifier\b", "event.customer.id"),
    (r"\baccount\b", "event.account_id"),
]


def _fact(subj: str, ctx: _Ctx, info: dict) -> str:
    s = re.sub(r"\s+", " ", subj).strip(" ,.")
    if not s:
        raise ParseError("empty subject")
    if re.search(r"\bbeneficiary\b", s) and re.search(r"\bago\b|\bminutes\b|\bsince\b", s):
        return "counterparty.mins_since_beneficiary_add"
    if re.search(r"\bfirst paid\b|\bfirst (?:sent|payment)\b", s) and re.search(r"\bdays?\b", s):
        return "counterparty.first_seen_days"
    if re.search(r"\bconfirmed\b", s) and re.search(r"\bfraud", s):
        return "counterparty.confirmed_fraud"
    if re.search(r"\bpayee\b", s) and re.search(r"\bnew\b|\bnever paid\b", s) and not re.search(r"\b(?:sum|total|transfers)\b", s):
        return "counterparty.is_new"
    if re.search(r"\bhome\b", s) and re.search(r"\bwhether\b|\bis (?:exactly )?(?:the )?customer'?s? home\b", s):
        return "txn.geo_is_home"
    if re.search(r"\brisk score\b|\bscore\b|\bcredit\b|\bvelocity\b", s):
        return "unknown.score"
    feat = _feature(s, info)
    if feat is not None:
        return feat
    if "window" in info:
        raise ParseError(f"window on a non-feature subject {s!r}")
    for pat, name in _FIELDS:
        if re.search(pat, s):
            return name
    raise ParseError(f"unknown subject {s!r}")


# ----------------------------------------------------------------------------
# public
# ----------------------------------------------------------------------------

def parse_rule(text: str) -> dict:
    """Compile one rule text. Raises ParseError when not confident."""
    if not isinstance(text, str) or not text.strip():
        raise ParseError("empty text")
    outcome, rest = _outcome(text)
    ctx = _Ctx()
    cond_text = _protect(rest, ctx)
    when = _cond(cond_text, ctx)

    # every number and quoted value of the condition must have been used
    nums_in_text = [int(n) for n in re.findall(r"(?<![\w.])-?\d+(?![\w]|\.\d)", re.sub(r"qq\d+qq|pp\d+pp|ll\d+ll", " ", cond_text))]
    for n in ctx.used_numbers:
        if n in nums_in_text:
            nums_in_text.remove(n)
    if nums_in_text:
        raise ParseError(f"numbers not used: {nums_in_text}")
    if set(range(len(ctx.quotes))) - ctx.used_quotes:
        raise ParseError("quoted values not used")
    return {"when": when, **outcome}
