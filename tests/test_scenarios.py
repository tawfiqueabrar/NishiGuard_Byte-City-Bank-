"""End-to-end scenario tests over HTTP (app.main.app via httpx ASGITransport).

Rules are injected by monkeypatching app.rules.compiler.compile_ruleset: the fake looks up the
ruleset JSON's "version" in RULESETS. Every expected value below is worked out by hand from the
spec (Problem Statement §6-§10, Rule Language §1.4-§1.6), never copied from the server.
"""

from __future__ import annotations

import asyncio
import copy
import time
import uuid

import httpx
import pytest
import pytest_asyncio

from app.main import app
from app.rules import compiler
from app.rules.types import CompiledRule, CompiledRuleset

pytestmark = pytest.mark.asyncio

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}
CUST2 = {**CUST, "id": "C-2"}


def rule(id, priority, when, decision="HOLD", reason="ACCOUNT_TAKEOVER", freeze=False, stop=False, enabled=True):
    return CompiledRule(id, priority, enabled, when, decision, reason, freeze, stop, text=id)


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


RULESETS = {
    "EMPTY": [],
    # HOLD anything of 1000 or more
    "HOLD1000": [rule("H", 10, leaf("event.amount", "gte", 1000))],
    "ALLHOLD": [rule("ALL", 10, {"all": []})],
    # reads a feature but never matches
    "COUNT": [rule("C", 10, leaf("f.out_count_10m", "gte", 100))],
    "VERDICTS": [
        rule("CF", 5, leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", stop=True),
        rule("BIG", 10, leaf("event.amount", "gte", 10000)),
    ],
    "FREEZE": [rule("FZ", 10, leaf("event.amount", "eq", 7777), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)],
    "FACTS": [
        rule("R1", 1, {"not": leaf("txn.hour", "is_missing")}, "APPROVE", "NONE", stop=True),
        rule("R2", 2, leaf("f.failed_logins_30m", "gte", 1)),
        rule("R3", 3, leaf("f.cashouts_10m", "gte", 1), enabled=False),
        rule("R4", 4, {"all": [leaf("event.amount", "gte", 1), leaf("f.mins_since_sim_swap", "lte", 5)]}),
    ],
    "FAILED60": [rule("F60", 10, leaf("f.failed_logins_60m", "gte", 1))],
}


@pytest.fixture(autouse=True)
def fake_compiler(monkeypatch):
    async def compile_ruleset(rj):
        return CompiledRuleset(rj["version"], rj["default"]["decision"], rj["default"]["reason"],
                               copy.deepcopy(RULESETS[rj["version"]]))
    monkeypatch.setattr(compiler, "compile_ruleset", compile_ruleset)
    monkeypatch.setattr(compiler, "precompile", lambda rj: None)


@pytest_asyncio.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=10) as c:
        yield c


def rules_json(version):
    return {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": r.id, "priority": r.priority, "enabled": r.enabled, "text": r.id} for r in RULESETS[version]]}


class Night:
    """One fresh session; builds valid events."""

    def __init__(self, client, version="EMPTY", gap_ms=1500, capacity=5, balances=None):
        self.c = client
        self.sid = "S-" + uuid.uuid4().hex[:10]
        self.version = version
        self.gap_ms = gap_ms
        self.capacity = capacity
        self.balances = balances or {"A-1": 100_000, "A-2": 5_000}

    def ev(self, seq, type_, ts="2026-12-10T23:00:00+06:00", **fields):
        e = {"session_id": self.sid, "seq": seq, "type": type_, "ts": ts, "received_at": ts}
        e.update(fields)
        return e

    async def start(self):
        accounts = [{"account_id": a, "customer_id": "C-" + a[2:], "balance": b} for a, b in self.balances.items()]
        cfg = {"night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
               "hold_capacity_per_hour": self.capacity, "gap_timeout_ms": self.gap_ms,
               "accounts": accounts, "rules": rules_json(self.version)}
        status, body = await self.post(self.ev(1, "SESSION_START", "2026-12-10T22:30:00+06:00", config=cfg))
        assert (status, body) == (200, ACK)
        return self

    async def post(self, event):
        r = await self.c.post("/decide", json=event) if isinstance(event, dict) else \
            await self.c.post("/decide", content=event, headers={"content-type": "application/json"})
        return r.status_code, r.json()

    def transfer(self, seq, amount, acc="A-1", cp="X-1", rail="NPSB", ts="2026-12-10T23:00:00+06:00", cust=CUST):
        return self.ev(seq, "TRANSFER", ts, customer=cust, account_id=acc, amount=amount, rail=rail,
                       device_id="D-1", geo="Dhaka",
                       counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": None})

    def cashout(self, seq, amount, acc="A-1", ts="2026-12-10T23:00:00+06:00"):
        return self.ev(seq, "MFS_CASHOUT", ts, customer=CUST, account_id=acc, amount=amount, agent_id="AG", geo="Dhaka")

    def salary(self, seq, amount, acc="A-1", ts="2026-12-10T23:00:00+06:00"):
        return self.ev(seq, "SALARY_CREDIT", ts, customer=CUST, account_id=acc, amount=amount, source="ACME")

    def verdict(self, seq, ref, v, ts="2026-12-10T23:30:00+06:00"):
        return self.ev(seq, "ANALYST_VERDICT", ts, ref_seq=ref, verdict=v)

    def login(self, seq, success, ts="2026-12-10T23:00:00+06:00"):
        return self.ev(seq, "LOGIN", ts, customer=CUST, device_id="D-1", geo="Dhaka", success=success)

    def rules_update(self, seq, version, ts="2026-12-10T23:05:00+06:00"):
        return self.ev(seq, "RULES_UPDATE", ts, rules=rules_json(version))


def money(body):
    return body["decision"], body["reason_codes"], body["matched_rules"], body["actions"], body["balance_after"]


# ----------------------------------------------------------------------------
# 1. duplicates (PS §6, §8.4)
# ----------------------------------------------------------------------------

async def test_duplicates(client):
    n = await Night(client).start()
    first = await n.post(n.transfer(2, 1000))
    assert first[0] == 200 and money(first[1]) == ("APPROVE", ["NONE"], [], [], 99_000)
    assert await n.post(n.transfer(2, 1000)) == first
    later = n.transfer(2, 1000)
    later["received_at"] = "2026-12-10T23:00:09+06:00"
    assert await n.post(later) == first
    assert await n.post(n.transfer(2, 1001)) == (409, {"error": "PAYLOAD_MISMATCH"})

    assert await n.post(n.rules_update(3, "ALLHOLD")) == (200, ACK)
    held = await n.post(n.transfer(4, 1000))
    assert money(held[1]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["ALL"], [], 98_000)  # rules did change
    assert await n.post(n.transfer(2, 1000)) == first  # but seq 2 keeps its first answer


# ----------------------------------------------------------------------------
# 2. out of order (PS §6)
# ----------------------------------------------------------------------------

async def test_out_of_order_wave(client):
    n = await Night(client, "COUNT").start()
    events = {s: n.transfer(s, 1000 * (s - 2), ts=f"2026-12-10T23:0{s}:00+06:00") for s in (3, 4, 5)}

    async def send(seq, delay):
        await asyncio.sleep(delay)
        return seq, await n.post(events[seq])

    results = dict(await asyncio.gather(send(5, 0), send(4, 0.02), send(3, 0.04)))
    # processed as 3, 4, 5: balances 99000, 97000, 94000; earlier outgoing payments 0, 1, 2
    expected = {3: (99_000, 0), 4: (97_000, 1), 5: (94_000, 2)}
    for seq, (bal, count) in expected.items():
        status, body = results[seq]
        assert status == 200 and body["balance_after"] == bal and body["facts"] == {"f.out_count_10m": count}


# ----------------------------------------------------------------------------
# 3. dropped seq (PS §6.2, §8.4 STALE_SEQ)
# ----------------------------------------------------------------------------

async def test_dropped_seq(client):
    n = await Night(client, gap_ms=300).start()
    assert (await n.post(n.transfer(2, 1000)))[1]["balance_after"] == 99_000
    t0 = time.monotonic()
    status, body = await n.post(n.transfer(4, 1000))
    waited = time.monotonic() - t0
    assert status == 200 and body["balance_after"] == 98_000
    assert 0.25 <= waited < 2.0
    assert await n.post(n.transfer(3, 1000)) == (409, {"error": "STALE_SEQ"})


# ----------------------------------------------------------------------------
# 4. funds (PS §10.2 step 3)
# ----------------------------------------------------------------------------

async def test_funds_exact(client):
    n = await Night(client).start()
    assert money((await n.post(n.transfer(2, 5000, acc="A-2", cust=CUST2)))[1]) == ("APPROVE", ["NONE"], [], [], 0)
    status, body = await n.post(n.transfer(3, 1, acc="A-2", cust=CUST2))
    assert status == 200 and money(body) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 0)
    assert not body.get("facts")


async def test_concurrent_transfers_never_overspend(client):
    n = await Night(client).start()
    seqs = list(range(2, 27))  # 25 transfers of 300 from a 5000 balance

    async def send(seq):
        await asyncio.sleep((seq * 7 % 25) / 1000)  # shuffled arrival
        return seq, await n.post(n.transfer(seq, 300, acc="A-2", cust=CUST2))

    results = dict(await asyncio.gather(*(send(s) for s in seqs)))
    for seq in seqs:
        status, body = results[seq]
        assert status == 200
        k = seq - 1  # this is the k-th transfer in seq order
        if k <= 16:  # 16 x 300 = 4800 <= 5000
            assert money(body) == ("APPROVE", ["NONE"], [], [], 5000 - 300 * k)
        else:
            assert money(body) == ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 200)


# ----------------------------------------------------------------------------
# 5. hold capacity (PS §10.3)
# ----------------------------------------------------------------------------

async def test_hold_capacity_per_dhaka_hour(client):
    n = await Night(client, "HOLD1000", capacity=2).start()
    r = [await n.post(n.transfer(s, 1000, ts=ts)) for s, ts in [
        (2, "2026-12-10T23:05:00+06:00"), (3, "2026-12-10T23:30:00+06:00"),
        (4, "2026-12-10T23:59:59+06:00"), (5, "2026-12-11T00:00:00+06:00")]]
    assert money(r[0][1]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["H"], [], 99_000)
    assert money(r[1][1]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["H"], [], 98_000)
    assert money(r[2][1]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["H"], [], 97_000)
    assert money(r[3][1]) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["H"], [], 96_000)


# ----------------------------------------------------------------------------
# 6. verdicts (PS §10.4)
# ----------------------------------------------------------------------------

async def test_verdicts(client):
    n = await Night(client, "VERDICTS").start()
    s, b = await n.post(n.transfer(2, 10_000, cp="X-9"))
    assert money(b) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["BIG"], [], 90_000)
    assert b["facts"] == {"counterparty.confirmed_fraud": False}
    assert await n.post(n.verdict(3, 2, "FRAUD")) == (200, ACK)                    # releases 10000
    assert (await n.post(n.transfer(4, 100, cp="X-1")))[1]["balance_after"] == 99_900

    assert money((await n.post(n.transfer(5, 10_000, cp="X-1")))[1])[0] == "HOLD"   # 89900
    assert await n.post(n.verdict(6, 5, "LEGIT")) == (200, ACK)                    # captured: stays debited
    assert (await n.post(n.transfer(7, 100, cp="X-1")))[1]["balance_after"] == 89_800
    assert await n.post(n.verdict(8, 5, "LEGIT")) == (200, ACK)                    # repeated: nothing
    assert (await n.post(n.transfer(9, 100, cp="X-1")))[1]["balance_after"] == 89_700

    # held INTERNAL transfer to A-2: receiver credited only on LEGIT
    assert money((await n.post(n.transfer(10, 10_000, cp="A-2", rail="INTERNAL")))[1])[0] == "HOLD"  # 79700
    assert (await n.post(n.salary(11, 1, acc="A-2")))[1]["balance_after"] == 5_001
    assert await n.post(n.verdict(12, 10, "LEGIT")) == (200, ACK)
    assert (await n.post(n.salary(13, 1, acc="A-2")))[1]["balance_after"] == 15_002

    # verdict on an approved transfer: no money effect
    assert money((await n.post(n.transfer(14, 100, cp="X-2")))[1])[0] == "APPROVE"  # 79600
    assert await n.post(n.verdict(15, 14, "LEGIT")) == (200, ACK)
    assert (await n.post(n.transfer(16, 100, cp="X-3")))[1]["balance_after"] == 79_500

    # FRAUD on that approved transfer confirms its payee for later transfers
    assert await n.post(n.verdict(17, 14, "FRAUD")) == (200, ACK)
    s, b = await n.post(n.transfer(18, 100, cp="X-2"))
    assert money(b) == ("DECLINE", ["MULE_ACTIVITY"], ["CF"], [], 79_500)
    assert b["facts"] == {"counterparty.confirmed_fraud": True}
    s, b = await n.post(n.transfer(19, 100, cp="X-9"))                              # FRAUD at seq 3
    assert b["facts"] == {"counterparty.confirmed_fraud": True} and b["decision"] == "DECLINE"
    s, b = await n.post(n.transfer(20, 100, cp="X-3"))
    assert money(b) == ("APPROVE", ["NONE"], [], [], 79_400)


# ----------------------------------------------------------------------------
# 7. freeze (PS §10.2 step 6, §10.5)
# ----------------------------------------------------------------------------

async def test_freeze(client):
    n = await Night(client, "FREEZE").start()
    s, b = await n.post(n.transfer(2, 7777))
    assert money(b) == ("DECLINE", ["MULE_ACTIVITY"], ["FZ"], [{"type": "FREEZE", "account_id": "A-1"}], 100_000)
    s, b = await n.post(n.transfer(3, 1))
    assert money(b) == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 100_000)
    s, b = await n.post(n.salary(4, 500))
    assert money(b) == ("APPROVE", ["NONE"], [], [], 100_500)
    s, b = await n.post(n.cashout(5, 1))
    assert money(b) == ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 100_500)


# ----------------------------------------------------------------------------
# 8. facts (PS §8.2 facts, RL §1.6)
# ----------------------------------------------------------------------------

async def test_facts_of_enabled_rules_only(client):
    n = await Night(client, "FACTS").start()
    assert await n.post(n.login(2, False, ts="2026-12-10T22:50:00+06:00")) == (200, ACK)
    s, b = await n.post(n.transfer(3, 1000, ts="2026-12-10T23:00:00+06:00"))
    # R1 matches and stops; R2/R4 facts still reported; R3 is disabled; event.* never echoed
    assert b["facts"] == {"txn.hour": 23, "f.failed_logins_30m": 1, "f.mins_since_sim_swap": None}
    assert money(b) == ("APPROVE", ["NONE"], ["R1"], [], 99_000)


async def test_new_feature_sees_events_before_the_update(client):
    n = await Night(client).start()
    assert await n.post(n.login(2, False, ts="2026-12-10T23:00:00+06:00")) == (200, ACK)
    assert await n.post(n.rules_update(3, "FAILED60")) == (200, ACK)
    s, b = await n.post(n.transfer(4, 1000, ts="2026-12-10T23:10:00+06:00"))
    assert b["facts"] == {"f.failed_logins_60m": 1}
    assert money(b) == ("HOLD", ["ACCOUNT_TAKEOVER"], ["F60"], [], 99_000)


# ----------------------------------------------------------------------------
# 9. validation (PS §8.4): a 400 doesn't use up the seq
# ----------------------------------------------------------------------------

async def test_validation_errors_do_not_take_the_seq(client):
    n = await Night(client).start()
    good = n.transfer(2, 1000)
    no_amount = {k: v for k, v in good.items() if k != "amount"}
    bad_cases = [
        (b"{not json", "MALFORMED_JSON"),
        (b"[1, 2]", "MALFORMED_JSON"),
        (no_amount, "MISSING_FIELD"),
        ({**good, "amount": None}, "MISSING_FIELD"),
        ({**good, "amount": True}, "INVALID_FIELD"),
        ({**good, "amount": 0}, "INVALID_FIELD"),
        ({**good, "rail": "SWIFT"}, "INVALID_FIELD"),
        ({**good, "ts": "2026-12-10 23:00:00"}, "INVALID_FIELD"),
        ({**good, "type": "WIRE"}, "UNKNOWN_TYPE"),
        ({**good, "session_id": "S-NEVER-STARTED"}, "UNKNOWN_SESSION"),
        ({**good, "account_id": "A-404"}, "UNKNOWN_ACCOUNT"),
        (n.transfer(2, 1000, rail="INTERNAL", cp="A-404"), "UNKNOWN_ACCOUNT"),
    ]
    for bad, code in bad_cases:
        assert await n.post(bad) == (400, {"error": code}), code
    s, b = await n.post(good)
    assert s == 200 and money(b) == ("APPROVE", ["NONE"], [], [], 99_000)
    s, b = await n.post(n.transfer(3, 1000))
    assert b["balance_after"] == 98_000


# ----------------------------------------------------------------------------
# 10. isolation (PS §6)
# ----------------------------------------------------------------------------

async def test_sessions_are_isolated(client):
    a = await Night(client, "FREEZE").start()
    b = await Night(client, "FREEZE").start()
    ra, rb = await asyncio.gather(a.post(a.transfer(2, 7777)), b.post(b.transfer(2, 1000)))
    assert money(ra[1])[3] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert money(rb[1]) == ("APPROVE", ["NONE"], [], [], 99_000)
    s, body = await b.post(b.transfer(3, 1000))
    assert money(body) == ("APPROVE", ["NONE"], [], [], 98_000)  # A-1 in session b is not frozen
    s, body = await a.post(a.transfer(3, 1000))
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"] and body["balance_after"] == 100_000
