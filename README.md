<div align="center">

# NishiGuard — Byte City Bank

**A real-time fraud rule engine for the _Night Watch_ challenge · RUET CSE Fest 2K27 AI Hackathon**

Rules arrive in plain English. NishiGuard compiles them into exact conditions, replays the
bank's night event by event, and returns one decision per event within the 8-second limit:
**APPROVE**, **HOLD** or **DECLINE**, with reasons, the matched rules, the facts it read, and the ledger balance.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-565%20passing-2ea44f)](#testing)
[![Night 0](https://img.shields.io/badge/Night%200%20replay-40%2F40-2ea44f)](#replaying-a-night)
[![Deploy](https://img.shields.io/badge/deploy-Render-46E3B7?logo=render&logoColor=white)](https://nishiguard-byte-city-bank.onrender.com)

**Live:** https://nishiguard-byte-city-bank.onrender.com

</div>

---

## Table of contents

1. [What it does](#what-it-does)
2. [The dashboard (screenshots)](#the-dashboard)
3. [Architecture](#architecture)
4. [How one event is decided](#how-one-event-is-decided)
5. [The English rule compiler](#the-english-rule-compiler)
6. [Facts and features](#facts-and-features)
7. [API reference](#api-reference)
8. [Project layout](#project-layout)
9. [Running locally](#running-locally)
10. [Testing](#testing)
11. [Replaying a night](#replaying-a-night)
12. [Deployment](#deployment)
13. [Configuration](#configuration)
14. [Design decisions](#design-decisions)
15. [Known limitations](#known-limitations)

---

## What it does

Byte City Bank's fraud desk runs one **night** at a time. A night is a stream of banking events
(logins, SIM swaps, transfers, MFS cash-outs, card payments, analyst verdicts, …) sent to
`POST /decide`, sometimes **out of order**, sometimes **duplicated**, and from **several nights at once**.

For each event NishiGuard:

| | Responsibility | Where |
|---|---|---|
| ✅ | Rejects bad input with the exact error code (`MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`) | `app/validation.py` |
| 🔢 | Processes events strictly in `seq` order per night, waiting up to `gap_timeout_ms` for a missing one | `app/session.py` |
| 🔁 | Answers a duplicate with **exactly** its first answer; a changed payload gets `409 PAYLOAD_MISMATCH`, a late one `409 STALE_SEQ` | `app/session.py` |
| 🗣️ | Compiles English rule text into an exact condition tree, instantly and deterministically | `app/rules/parser.py`, `compiler.py` |
| 📊 | Computes 49 history features (counts, sums, maxima, distinct values, "minutes since …") over sliding windows | `app/features.py` |
| ⚖️ | Runs the rules, applies hold capacity and freezes, and keeps the ledger (debit, hold, release, capture) | `app/pipeline.py`, `app/rules/evaluator.py` |

Each night's state lives in memory and is isolated per session. Nights never share state, and there is no global lock.

---

## The dashboard

`GET /` serves a small demo dashboard (`app/static/index.html`, one HTML file with no build step).
The grader only calls `/health` and `/decide`; the dashboard is there so a person can watch the engine work.

### 1. Overview

![Dashboard overview](docs/screenshots/01-dashboard-overview.png)

The whole page on first load. From top to bottom: the header with the live health pill, four status
cards, the **Night 0 replay** panel and the **Live rule lab**.

### 2. Header and status cards

![Header and status cards](docs/screenshots/02-header-and-status.png)

| Part | What it shows |
|---|---|
| **NishiGuard // Byte City Bank** | Project name and tagline. |
| **Health pill** (top right) | Calls `GET /health` on load and every 10 seconds. Green `ONLINE · 18 ms` shows the round-trip time; red `DEGRADED` / `OFFLINE` means the service did not answer `{"status":"ok"}`. |
| **Endpoints** | The two graded endpoints: `/health` and `/decide`. |
| **Rules** | Rules are written in English and compiled into JSON conditions. |
| **Ordering** | Events are processed in `seq` order; a missing seq is waited for up to 1.5 s (`gap_timeout_ms`). |
| **Last replay** | The score of the last Night 0 replay run from this page, such as `7/7`. |

### 3. Night 0 replay

![Night 0 replay, 7 of 7 correct](docs/screenshots/03-night0-replay.png)

**▶ Run Night 0** sends the 7 official events of the practice night (`docs/Night_Watch_Night_0.json`,
night P-03) to `/decide` under a fresh session id. It then compares every graded field with the expected answer.

| Column | Meaning |
|---|---|
| **seq / type** | The event's sequence number and type. |
| **decision** | `ACK` for non-money events; `APPROVE` / `HOLD` / `DECLINE` for money events (colour-coded). |
| **reasons** | `reason_codes`: the fraud family of the matched rules, or a system code such as `INSUFFICIENT_FUNDS`. |
| **rules** | `matched_rules`: the ids of the rules that matched. |
| **balance** | `balance_after`: the account's available balance after the event. |
| **facts** | Every non-event fact that an enabled rule reads, as the engine saw it **before** this event. |
| **ms** | Round-trip time of that request. |
| **check** | `PASS` when status, decision, reasons, rules, actions, balance and every fact equal the expected answer. |

Row 6 is the interesting one. A transfer to a new payee arrives 15 minutes after a SIM swap and after 2
failed logins. `R-ATO-02` needs either an amount of 50 000 or more or a recent outgoing payment, so it does
**not** match. `R-ATO-03` matches, so the transfer is **HELD** as `ACCOUNT_TAKEOVER`, and 15 000 is
reserved (80 000 → 65 000).

### 4. Live rule lab — a rule matches

![Rule lab: HOLD](docs/screenshots/04-live-rule-lab-hold.png)

Write any rule in plain English, press **⏻ Start night**, then send transfers.

| Control | What it does |
|---|---|
| **Rule text box** | The English text of rule `R-LAB-1`. It is sent inside a `SESSION_START` and compiled by the engine in real time. |
| **⏻ Start night** | Opens a new night `LAB-…` with one account (`A-1`, balance 80 000) and your rule. The status text shows `night LAB-… live`. |
| **amount** | Amount of the next transfer, in Taka. |
| **new payee** | Checked: the payee has never been paid (`counterparty.first_seen = null`). Unchecked: a known payee. |
| **➤ Send transfer** | Sends the next `TRANSFER` (seq +1, two minutes after the previous one). |
| **Response log** | Each raw JSON answer, newest first, with HTTP status and latency. |

Here a 25 000 transfer to a new payee matches the rule: **HOLD** as `SOCIAL_ENGINEERING_SCAM`,
`matched_rules: ["R-LAB-1"]`, and the amount is reserved (80 000 → 55 000).

### 5. Live rule lab — the rule does not match

![Rule lab: APPROVE](docs/screenshots/05-live-rule-lab-approve.png)

A 5 000 transfer is below the rule's 20 000 threshold, so no rule matches and the ruleset default applies:
**APPROVE**, and the balance drops from 55 000 to 50 000. `facts` still lists `counterparty.is_new`, because
the response carries every fact an enabled rule reads, whether that rule matched or not.

---

## Architecture

```mermaid
flowchart LR
    G[Grader / client] -->|POST /decide| M[main.py<br/>HTTP layer]
    M --> V[validation.py<br/>400 checks]
    V --> S[session.py<br/>order · dedupe · gap timer]
    S -->|in seq order| P[pipeline.py<br/>ledger · holds · freeze]
    P --> E[rules/evaluator.py<br/>run rules]
    E --> F[facts.py + features.py<br/>built-ins · 49 features]
    S -. RULES_UPDATE / SESSION_START .-> C[rules/compiler.py]
    C --> O[overrides.py]
    C --> PR[parser.py<br/>deterministic]
    C --> L[llm.py<br/>fallback only]
```

* **One process, one worker.** All state is in memory (`--workers 1`). A second worker would split the bank in two.
* **asyncio, no threads.** Bookkeeping happens in synchronous stretches between `await`s, so asyncio's single
  thread makes it atomic. Each night has its own `asyncio.Lock` and a "pump" task that processes `next_seq`
  while it is buffered.
* **Requests never do the processing themselves.** Each request puts its event in the session buffer and awaits a
  future. If the client drops the connection, processing can't be cancelled half-way.

---

## How one event is decided

### 1. Validate (stateless) — `app/validation.py`

* The body must be a JSON object, otherwise `400 MALFORMED_JSON`.
* The envelope needs `session_id`, `seq ≥ 1`, `type`, `ts` and `received_at`. Timestamps must be exactly
  `YYYY-MM-DDTHH:MM:SS+06:00`.
* The type must be one of the 15 event types, otherwise `UNKNOWN_TYPE`. Each type's own required fields are then checked.
* Types are strict: **booleans are not integers** (`type(x) is int`), `memo` may be absent or null, and
  `counterparty.first_seen` must be present but may be null.

### 2. Order and deduplicate (per session) — `app/session.py`

| Situation | Answer |
|---|---|
| Same `seq`, same payload, already answered | The stored answer, byte for byte, even after the rules changed |
| Same `seq`, different payload | `409 PAYLOAD_MISMATCH` |
| `seq` the night already gave up on, or that lies in the past | `409 STALE_SEQ` |
| `seq` arrives early | Buffered until its turn |
| A gap that lasts `gap_timeout_ms` | The missing seqs are given up and the night moves on |
| Unknown session | `400 UNKNOWN_SESSION` |
| Money event on an account the night does not have | `400 UNKNOWN_ACCOUNT` |

A `400` changes nothing, is not stored, and does **not** use up its seq.

### 3. Decide (in seq order) — `app/pipeline.py`

| Step | What happens |
|---|---|
| **Money in** (`SALARY_CREDIT`, `REMITTANCE_IN`) | Always credited, even into a frozen account → `APPROVE`. |
| **Frozen?** | Money out of a frozen account → `DECLINE` `ACCOUNT_FROZEN`. |
| **Funds?** | Amount above the available balance → `DECLINE` `INSUFFICIENT_FUNDS`. |
| **Rules** | Facts are read *before* any state changes. Enabled rules run sorted by `(priority, id)`, and a matching `stop` rule ends the walk. |
| **Hold capacity** | Counted per Dhaka clock hour of the event's `ts`. When the hour is full, a HOLD becomes `APPROVE` `HOLD_CAPACITY_EXCEEDED`. |
| **Freeze** | A matched DECLINE rule with `freeze` → `actions: [FREEZE]`. The freeze lasts for the rest of the night. |
| **Apply** | APPROVE debits (and credits an `INTERNAL` receiver), HOLD reserves, DECLINE changes nothing. |
| **Analyst verdict** | `FRAUD` releases an open hold and marks a transfer's payee as confirmed fraud. `LEGIT` captures the hold. |

When several rules match: the decision is the most severe (DECLINE > HOLD > APPROVE); the reasons are listed in
evaluation order without duplicates; and the account freezes if any matched DECLINE rule freezes.

---

## The English rule compiler

Every rule arrives as **one sentence of English**, for example:

> If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was
> swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.

which compiles to:

```json
{
  "when": { "all": [
    { "fact": "f.failed_logins_45m",   "op": "gte", "value": 2 },
    { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 }
  ]},
  "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false, "stop": false
}
```

For each rule text, `app/rules/compiler.py` tries these sources in order:

1. **Cache.** The sha256 of the text, so a text is compiled once per process.
2. **Overrides.** `app/rules/overrides.py` holds hand-compiled forms of the known Night 0 rules.
3. **Deterministic parser.** `app/rules/parser.py` (about 700 lines of regex-driven grammar) follows the desk's
   conventions in Rule Language §1.7: boundaries ("X or more" → `gte`, "more than X" → `gt`), `all` / `any` / `not`,
   lists, quoted values, windows, "with the current one also counting", freeze and stop. It is
   **conservative**: if it is unsure (an unknown phrase, or a number or quoted value it did not use), it raises
   `ParseError` instead of guessing.
4. **LLM fallback.** `app/rules/llm.py` is OpenAI-compatible or Anthropic, configured by environment variables. Each
   answer goes through a strict validator: known facts only, integer ops get integers, and every number and string
   must appear in the text. A failed answer is retried once with the errors attached.

Compiling a ruleset is capped at **6.5 s**, inside the 8 s request limit. A rule that misses the budget runs as
"never matches" until its compile finishes; then the real rule is swapped in (*late swap*). Rules events are
**always ACKed** (never `422`), because the expected answer for them is always the ACK.

> **Why a deterministic parser?** The first version used only the LLM. A free-tier model was slower than the
> compile budget, so new rule texts compiled to "never match" for the first events of every night. The parser
> compiles instantly and gives the same answer every time. It reproduces 39 of the 41 cases of
> `tests/compiler_cases.json` exactly. The other 2 differ only in the name chosen for an undefined fact, which
> the spec does not grade.

Type traps are honoured. *"whether the payee is new equals the number 1"* compiles to
`{"fact":"counterparty.is_new","op":"eq","value":1}`, which **never** matches, because booleans are not numbers.

---

## Facts and features

A rule reads three kinds of facts (Rule Language §1.5). The keyword catalogue in `app/rules/keywords.py`
lists all 93 of them.

| Kind | Examples | Source |
|---|---|---|
| **Event fields** | `event.amount`, `event.rail`, `event.memo`, `event.customer.segment` | The current event, by dotted path |
| **Built-ins** | `account.balance`, `txn.hour`, `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`, `counterparty.is_new`, `counterparty.first_seen_days`, `counterparty.confirmed_fraud`, `counterparty.mins_since_beneficiary_add` | `app/facts.py` |
| **Features** (49) | `f.out_count_10m`, `f.failed_logins_45m`, `f.mins_since_sim_swap`, `f.agents_90m`, `f.dev_big_60m`, `f.out_sum_30m_inc`, `f.last_memo`, … | `app/features.py` |

The features are **data-driven**. Each one is a single row of `SPECS` (event types, grouping key, window,
aggregate, and whether the current event counts), and one generic `compute()` evaluates them all. The rules
come from Rule Language §1.6:

* the window is `[t − W, t]`, both ends included, and "minutes since" values are rounded down;
* only *processed, valid, non-duplicate* events count;
* a fact that is missing, null, or of the wrong type makes a leaf **false**, for every operator except
  `is_missing` (including `neq` and `not_in`);
* anything the keyword table does not define (an unlisted window, a "risk score") is missing. It is never
  approximated.

---

## API reference

### `GET /health`

```http
200 OK
{"status": "ok"}
```

### `POST /decide`

One event in, one decision out. A money-out example:

```bash
curl -s -X POST https://nishiguard-byte-city-bank.onrender.com/decide \
  -H 'content-type: application/json' \
  -d '{"session_id":"S-014","seq":6,"type":"TRANSFER",
       "ts":"2026-12-10T23:20:00+06:00","received_at":"2026-12-10T23:20:03+06:00",
       "customer":{"id":"C-113","segment":"SALARIED","age_band":"26-35","avg_monthly_out":30000,
                   "home_geo":"Rajshahi","account_age_days":1460,"last_active_days":1},
       "account_id":"A-113","rail":"NPSB","device_id":"D-ff02","geo":"Dhaka","amount":15000,
       "counterparty":{"account_id":"X-771","bank":"Eastern Bank","name":"Rakib Traders","first_seen":null},
       "memo":"invest bonus"}'
```

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": true,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
}
```

(This response needs the earlier events of the same night; see `docs/Night_Watch_Night_0.json`.)

Every non-money event gets the ACK:

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

### Errors

| Status | `error` | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | The body is not JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | A required field is absent or null |
| 400 | `INVALID_FIELD` | Wrong type, bad enum, bad timestamp, negative amount, … |
| 400 | `UNKNOWN_TYPE` | `type` is not one of the 15 event types |
| 400 | `UNKNOWN_SESSION` | No `SESSION_START` was seen for this `session_id` |
| 400 | `UNKNOWN_ACCOUNT` | A money event (or an `INTERNAL` transfer's payee) names an account the night does not have |
| 409 | `PAYLOAD_MISMATCH` | A seq that was already used, with a different payload |
| 409 | `STALE_SEQ` | A seq the night has already moved past |

---

## Project layout

```
app/
  main.py            HTTP layer: GET /, GET /health, POST /decide, keep-alive task
  validation.py      stateless 400 checks
  session.py         per-night ordering, dedupe, reorder buffer, gap timer, locks
  pipeline.py        ledger, holds, hold capacity, freezes, analyst verdicts
  facts.py           built-in facts
  features.py        the 49 history features (one SPECS table + one compute())
  state.py           Account / Hold / HistEntry / SessionState dataclasses
  constants.py       enums and event-type sets
  timeutil.py        strict +06:00 timestamp parsing, Dhaka hour buckets
  errors.py          ApiError -> {"error": code}
  static/index.html  demo dashboard
  rules/
    compiler.py      cache -> overrides -> parser -> LLM, validator, budget, late swap
    parser.py        deterministic English -> condition compiler
    evaluator.py     condition semantics, rule ordering, combining matches
    keywords.py      the keyword catalogue (93 keywords)
    overrides.py     hand-compiled Night 0 rules
    llm.py           LLM client (env-configured)
    prompt.md        LLM system prompt (keyword table injected)
    types.py         CompiledRule / CompiledRuleset / RuleResult
tests/               565 offline tests + 1 live LLM accuracy test
tools/replay.py      replays a night file against a running server and diffs every graded field
docs/                problem statement, rule language, Night 0, plan, contracts, screenshots
render.yaml          Render Blueprint (deployment)
Dockerfile           container image
.github/workflows/keepalive.yml   outside pinger that keeps the free instance awake
```

---

## Running locally

Requires **Python 3.12**.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Open http://localhost:8000 for the dashboard, or check `curl localhost:8000/health`.

The LLM is optional. Without `LLM_API_KEY`, rules compile through the overrides and the deterministic parser
only. To enable the fallback, copy `.env.example` to `.env` and fill it in.

With Docker:

```bash
docker build -t nishiguard .
docker run -p 8000:8000 nishiguard
```

---

## Testing

```bash
pytest -q            # 565 offline tests, about 8 s
pytest -m live -q -s # measures LLM compile accuracy on tests/compiler_cases.json (needs LLM_API_KEY)
```

| File | Tests | Covers |
|---|---:|---|
| `test_validation.py` | 146 | every 400 code, strict types, timestamps, optional and nullable fields |
| `test_evaluator.py` | 87 | every operator, missing and wrong-type facts, `not`, ordering, stop, combining |
| `test_features.py` | 83 | windows, "current also counts", distinct / sum / max, minutes since |
| `test_compiler.py` | 74 | validator, cache, overrides, LLM path with a fake LLM, budget, late swap, fallback model |
| `test_parser.py` | 53 | 41 reference cases (type-strict), paraphrases, the "number 1" trap, declining when unsure |
| `test_keywords.py` | 34 | the keyword catalogue matches the PDF |
| `test_facts.py` | 30 | built-in facts |
| `test_pipeline.py` | 26 | ledger, holds, capacity, freeze, verdicts |
| `test_session.py` | 21 | ordering, duplicates, gaps, stale seqs, concurrency, isolation |
| `test_scenarios.py` | 12 | whole nights end to end |

`tests/conftest.py` switches the LLM off for every offline test, so a developer's real API key in `.env` never
makes the suite call the network.

---

## Replaying a night

`tools/replay.py` sends a night file to a running server and compares every graded field: status, `decision`,
`reason_codes`, `matched_rules`, `actions`, `balance_after`, and each fact.

```bash
python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000
python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000 --dup                # every event twice
python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000 --shuffle-window 3   # out of order
python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000 --session-suffix -t2 # replay again
```

Current results against the live service:

| Mode | Result |
|---|---|
| In order | **40 / 40** checks |
| Duplicates (`--dup`) | **76 / 76** checks |
| Shuffled (`--shuffle-window 3`) | **40 / 40** checks |
| 10 shuffled nights in parallel (local) | **10 × 40 / 40** checks |

---

## Deployment

The service runs on **Render** in the Singapore region, as described by [`render.yaml`](render.yaml), a Render
Blueprint. Every push to `main` deploys automatically.

1. **Render → New → Blueprint**, then select this repository.
2. Render creates the `nishiguard-byte-city-bank` web service:
   `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`, health check `/health`.
3. Optionally, set the `LLM_*` variables under **Environment** to enable the LLM fallback.

**Staying awake.** Render's free plan puts the instance to sleep after 15 idle minutes, and a restart wipes the
in-memory nights. Two pingers prevent this:

* the app pings its own `/health` every 10 minutes (`app/main.py`, using `RENDER_EXTERNAL_URL`);
* a GitHub Actions workflow (`.github/workflows/keepalive.yml`) pings it from outside every 5 minutes. It can
  also wake an instance that has already gone to sleep.

**Fewer redeploys.** A redeploy also wipes memory, so `render.yaml` has a `buildFilter`: pushes that only change
`.github/`, `docs/`, `tests/`, `tools/` or `README.md` do not redeploy.

---

## Configuration

All settings are environment variables. None of them are needed to run the service.

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8000` | HTTP port |
| `LLM_PROVIDER` | `openai_compatible` | `openai_compatible` or `anthropic` |
| `LLM_BASE_URL` | – | Base URL of an OpenAI-compatible API |
| `LLM_API_KEY` | – | Turns the LLM fallback on; never logged |
| `LLM_MODEL` / `LLM_FALLBACK_MODEL` | – | Primary model, and the model tried when it fails |
| `LLM_REASONING_EFFORT` | – | Sent to the primary model only |
| `LLM_TIMEOUT_S` | `5` | Timeout per LLM call |
| `COMPILE_BUDGET_S` | `6.5` | Maximum time spent compiling a ruleset inside one request |
| `LLM_RETRY_WINDOW_S` | `120` | How long a rate-limited compile keeps retrying in the background |
| `KEEPALIVE_URL` | `RENDER_EXTERNAL_URL` | URL the self-pinger calls |
| `NO_OVERRIDES` / `NO_PARSER` | – | Set to `1` to skip a compiler stage (for testing) |

Secrets go only in `.env` (git-ignored) or in Render's Environment settings.

---

## Design decisions

* **The spec is applied exactly, even where it looks wrong.** The engine adds no fraud checks of its own. A
  rule that can never match (a type trap, an undefined fact) never matches.
* **Severity order when several rules match** (DECLINE > HOLD > APPROVE). The spec leaves this open. The choice
  sits in a single function, `evaluator.combine()`, so it is easy to change.
* **Rules events are never answered with 422.** The expected answer is always the ACK. When a ruleset fails to
  compile, the night keeps the previous ruleset, or uses the ruleset default after a failed `SESSION_START`.
* **Facts are computed before the event changes any state**, so `account.balance` and every feature describe
  the world *just before* this event.
* **Conservative parser first, LLM second.** A wrong translation costs marks on every event it touches, while a
  declined parse only costs time. The parser therefore refuses rather than guesses.

## Known limitations

* **State lives in memory.** A restart or redeploy ends the running nights. This follows from the single-worker
  design, and the keep-alive and build filter above reduce the risk. Only a paid instance that never sleeps
  removes it completely.
* **Finished nights are kept for the life of the process**, so duplicates stay answerable. Memory grows slowly
  with the number of nights.
* **The parser covers the desk's conventions, not arbitrary English.** A rule worded far outside them falls back
  to the LLM, if one is configured. Otherwise the rule never matches, and this is logged.

---

<div align="center">

Built for the **Night Watch** problem · AI Hackathon · RUET CSE Fest 2K27 · with Puku + Claude

</div>
