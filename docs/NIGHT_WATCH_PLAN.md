# Night Watch — Complete Build Plan (RUET CSE Fest 2K27, Mission 01)

> Source files read: `Night_Watch_Problem_Statement.pdf` (17 pp), `Night_Watch_Rule_Language.pdf` (16 pp),
> `Night_Watch_Night_0.json` (practice night P-03).
> **Missing:** the PDF mentions a third document, *Night Watch Participant Guidelines* (rules of conduct + submission form).
> It is not in this folder. Get it from the organizers.

---

## 0. TL;DR: what you are building

You build **one HTTPS web service** (a backend API, no frontend) that acts as a bank's **real-time fraud rule engine**.

- `GET /health` returns `{"status":"ok"}` with HTTP 200.
- `POST /decide` receives **one banking event** (login, transfer, card payment, SIM swap, rules update, ...) and
  synchronously returns **one exact JSON decision**.

For each simulated night (`session_id`), your service must:

1. **Re-order** events by `seq`, because they arrive out of order, duplicated, late, or never.
2. **Keep the bank's state**: balances, holds, freezes, the full event history, and the analyst hold capacity.
3. **Compile fraud rules written in plain English** into exact logic, using the keyword table. The rules can be
   replaced in the middle of the night. **This is the "AI" part.**
4. **Evaluate** the rules: compute ~45 history-based features, apply the decision pipeline, and return the one correct answer.

Your answers are compared **field by field** against a reference implementation. There is exactly one correct answer
for every event, so **exactness wins. Being clever about fraud does not.** Adding your own fraud checks makes your
answers wrong.

### Contest facts
| Item | Value |
|---|---|
| Build window | 10 Dec 2026, 6:00 PM – 10:00 PM (BST, UTC+6). Submissions lock at 10 PM |
| Evaluation | 10 Dec 10 PM → 12 Dec 10 PM (48 h). **Your service must stay up the whole time** |
| You submit | Base URL + GitHub repo (public or shared with organizers) + explanation video (tie-break only) |
| Score | 100 marks over 9 dimensions, plus Taka saved (tie-break) |
| Request timeout | **8 s** per `/decide` call (this includes compiling rules and waiting for missing events) |

### Scoring dimensions (where the marks are)
| Dimension | Marks | What it really tests |
|---|---|---|
| Facts & features | **18** | Every value in `facts` (features + built-ins) computed exactly |
| Rule engine | **14** | English → rule compile + evaluation order, stop, decision, reason codes |
| Concurrency | **12** | ~30 simultaneous requests on the same account; no double-spend |
| Out-of-order handling | **12** | Reorder buffer, gap timeout, STALE_SEQ |
| Consequences (Taka) | **12** | Just apply the rules exactly (score = yours ÷ reference) |
| Ledger | **10** | `balance_after`, holds, verdicts, INTERNAL credits, freezes |
| Idempotency | **9** | Duplicates return the identical stored response; PAYLOAD_MISMATCH |
| Validation | **7** | 400 error codes |
| Isolation | **6** | Sessions never share state |

A wrong answer does not cascade: you're graded against "what's correct given **your** earlier answers".

---

## 1. Recommended setup (stack)

**Recommendation: Python 3.12 + FastAPI + uvicorn (single process, asyncio), in-memory state, Claude API for rule compilation.**

Why:
- **Single process + asyncio** makes per-session locking trivial and gives correct concurrency. **Do not run multiple
  workers** (`--workers 1`), because state is in memory and a second worker would split it.
- Python ints are arbitrary-precision ("numbers may exceed 32 bits"), and `unicodedata.normalize("NFC")` is built in.
- Nights are small, so computing features by scanning the history list is fast enough. You don't need a database.

What you need installed and set up:
| Need | Detail |
|---|---|
| Python 3.12, `pip` / `uv` | `fastapi`, `uvicorn[standard]`, `anthropic`, `orjson` (optional), `httpx` + `pytest` for tests |
| LLM API key | e.g. Anthropic (`claude-sonnet-5-5` for accuracy, or `claude-haiku-5-5` for speed). Keep it in an env var and **never commit it** |
| GitHub repo | Push early and often |
| Hosting with public HTTPS, **no sleeping**, 48 h uptime | Railway / Fly.io / Koyeb / a small VPS (+ Caddy for HTTPS) / Render **paid** tier. Avoid free tiers that sleep: a restart or cold start mid-night wipes in-memory state and blows past the 8 s timeout. Check whether the partners (Poridhi.io, GOTMYHOST) offer free credits |
| Uptime monitor | UptimeRobot / BetterStack pinging `/health` every 1–5 min (keeps the service warm and alerts you if it goes down) |
| Screen recorder | For the explanation video |

Alternative stacks (Node/TS, Go) work too. In JS, be careful with integers above 2^53.

### Suggested repo layout
```
night-watch/
  app/
    main.py            # FastAPI: /health, /decide, JSON parsing, HTTP codes
    validation.py      # 400 checks per event type
    session.py         # Session state, per-session lock, reorder buffer, dedupe store
    pipeline.py        # Decision pipeline (steps 1–7), ledger, holds, verdicts, freezes
    facts.py           # Built-in facts (account.*, txn.*, counterparty.*)
    features.py        # Data-driven implementation of every f.* keyword
    rules/
      keywords.py      # The keyword catalogue (names, types, descriptions) used by compiler + validator
      compiler.py      # English -> compiled rule JSON (LLM + cache + validator + retry)
      evaluator.py     # Condition evaluation with strict typing / missing semantics
      prompt.md        # System prompt for the compiler (keyword table + conventions + few-shots)
  tests/
    replay.py          # Replays Night_Watch_Night_0.json (and your own nights) against a running server
    nights/            # Your own hand-written test nights
    test_features.py, test_evaluator.py, test_compiler_cases.py
  requirements.txt, Dockerfile / Procfile, README.md
```

---

## 2. The API contract, exactly

### HTTP outcomes
| Your reply | Graded as |
|---|---|
| 200 + valid body | Compared field by field |
| 400 / 409 + `{"error": CODE}` | Correct only if that error is expected (status **and** code are graded) |
| 422 `COMPILATION_FAILED` | Only allowed on SESSION_START / RULES_UPDATE, and **never expected**, so it always loses that event's checks |
| Anything else, non-JSON, > 8 s | Every check on that event fails (a timeout also has no money effect) |

### Response body (200)
```json
{
  "decision": "APPROVE | HOLD | DECLINE | ACK",
  "reason_codes": ["..."],
  "matched_rules": ["rule ids in evaluation order"],
  "actions": [] or [{"type":"FREEZE","account_id":"A-..."}],
  "balance_after": 65000,          // money events only
  "facts": { "f.x": 1, ... },      // only for events that reached the rule engine
  "explanation": "..."             // required on money events, not scored
}
```
- **Non-money events** (LOGIN, SIM_SWAP, DEVICE_CHANGE, PASSWORD_RESET, BENEFICIARY_ADD, ANALYST_VERDICT,
  RULES_UPDATE, SESSION_START, SESSION_END) always get:
  `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`
- **Money-in** (SALARY_CREDIT, REMITTANCE_IN): APPROVE, `["NONE"]`, credit the balance, no rules.
- **Money-out** (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY): APPROVE / HOLD / DECLINE through the pipeline.

### Error codes (400 / 409)
| Status | Code | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | Body is not JSON or not a JSON object |
| 400 | `MISSING_FIELD` | A required field is absent or `null` (but `memo` may be absent/null, and `counterparty.first_seen` must be **present** but may be null) |
| 400 | `INVALID_FIELD` | Wrong type / impossible value: non-int or ≤0 amount (note: `true` is not an int), unknown rail/entry_mode/verdict/segment/age_band, bad timestamp format, etc. |
| 400 | `UNKNOWN_TYPE` | `type` is not one of the 15 event types |
| 400 | `UNKNOWN_SESSION` | No SESSION_START seen for this session_id |
| 400 | `UNKNOWN_ACCOUNT` | Money event's `account_id`, or an INTERNAL transfer's `counterparty.account_id`, is not in `config.accounts` |
| 409 | `PAYLOAD_MISMATCH` | A seq you already have arrives with a different payload |
| 409 | `STALE_SEQ` | The seq's slot was already given up (the night moved past it) |

**A 400 event changes nothing, is not stored, and does not take its seq's turn.** The grader may later send a valid
event with the same seq. Each invalid test event has exactly one problem.

Timestamp format is strictly `YYYY-MM-DDTHH:MM:SS+06:00`. Validate with a regex plus a real date parse.

Required fields per type (all required except `memo`):
| type | fields |
|---|---|
| ANALYST_VERDICT | ref_seq (int), verdict (FRAUD/LEGIT) |
| BENEFICIARY_ADD | customer, beneficiary{account_id, bank, name} |
| BILL_PAY | customer, account_id, amount, biller_category |
| CARD_TXN | customer, account_id, amount, card_id, merchant{id,category,country}, entry_mode (ONLINE/POS) |
| DEVICE_CHANGE | customer, old_device_id, new_device_id |
| LOGIN | customer, device_id, geo, success (bool) |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, memo? |
| PASSWORD_RESET | customer, device_id, method (open string) |
| REMITTANCE_IN | customer, account_id, amount, source_country |
| RULES_UPDATE | rules |
| SALARY_CREDIT | customer, account_id, amount, source |
| SESSION_END | – |
| SESSION_START | config{night_start, night_end, hold_capacity_per_hour, gap_timeout_ms, accounts[], rules} |
| SIM_SWAP | customer |
| TRANSFER | customer, account_id, amount, rail (NPSB/BEFTN/RTGS/INTERNAL), device_id, geo, counterparty{account_id, bank, name, first_seen}, memo? |

Customer block: id, segment (STUDENT/SALARIED/BUSINESS/ELDERLY/EXPAT_FAMILY/GENERAL), age_band (18-25/26-35/36-45/46-59/60+),
account_age_days, last_active_days, avg_monthly_out (can be 0), home_geo. Ignore unknown extra fields.

---

## 3. Ordering, duplicates, concurrency (24 marks: Out-of-order + Concurrency)

Per session keep: `next_seq` (starts at 1), `processed: {seq: (payload_fingerprint, status, body)}`,
`given_up: set`, `buffer: {seq: pending request}`, and one `asyncio.Lock`.

**On every incoming request** (after the stateless validation passes):
1. **Already processed seq**: if the payload matches, return the **stored** response (even if the rules have changed since).
   If it doesn't match, return `409 PAYLOAD_MISMATCH`.
2. **Seq in `given_up`** (or `< next_seq` and never processed): return `409 STALE_SEQ`.
3. **Seq == next_seq**: process it, store the response, `next_seq += 1`, then **drain** the buffer (process
   `next_seq` while it's buffered) and wake up those waiting requests with their responses.
4. **Seq > next_seq**: put it in the buffer and `await` its future. If the gap isn't filled within
   `gap_timeout_ms` (1500 ms), **give up** every missing seq below the lowest buffered one (add them to `given_up`),
   then process and drain. The HTTP request for the buffered event only returns once it has been processed.
5. **Same seq already in the buffer**: with the same payload, await the same future (same answer). With a different
   payload, return 409 PAYLOAD_MISMATCH.

Notes:
- Payload fingerprint: canonical JSON (sorted keys) of the event. **Judgment call:** exclude `received_at` from the
  fingerprint (it is "network noise" and no pipeline step uses it). Decide this and test it.
- The grader sends SESSION_START alone and waits for its ACK, so the session always exists before other events.
- "Rush hour" means up to ~30 concurrent requests. Because everything per session is serialized in seq order, there is
  no double-spend. Never process two events of the same session in parallel.
- A late copy of a dropped event arrives at least 4 s after you gave it up, so return `STALE_SEQ`.
- Sessions are fully isolated (a dict keyed by session_id). Several nights run at once, so use one lock **per
  session**, not a global one.
- Keep every request under 8 s: gap timeout 1.5 s + compile time + processing.

---

## 4. Bank mechanics / ledger (Ledger 10 + Taka 12)

State per account: `available` (starts at the opening balance), `frozen: bool`.
Per session: `holds: {seq: {account, amount, rail, cp_account, open: bool}}`,
`hold_count_by_hour: {"YYYY-MM-DDTHH": n}`, `confirmed_fraud_payees: set`.

**Decision pipeline for every valid, new money event (in order):**
1. **Money in** (SALARY_CREDIT / REMITTANCE_IN): credit (even into a frozen account), APPROVE `["NONE"]`, no rules, no facts.
2. **Frozen** account: DECLINE `["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`.
3. **Funds**: if `available < amount`, DECLINE `["INSUFFICIENT_FUNDS"]`.
4. **Rule engine**: evaluate the live ruleset → decision, reason_codes, matched_rules, facts.
5. **Hold capacity**: if the decision is HOLD and `hold_count[hour of event ts] >= hold_capacity_per_hour`, the decision
   becomes APPROVE, reason_codes becomes `["HOLD_CAPACITY_EXCEEDED"]`, and matched_rules is unchanged. Otherwise a final HOLD
   increments the counter. Capacity never comes back within that hour.
6. **Freeze**: if the final decision is DECLINE and **any matched DECLINE rule** has freeze=true, set
   `actions=[{"type":"FREEZE","account_id":...}]` and freeze the account for the rest of the night.
7. **Apply and store**: APPROVE debits the amount, HOLD reserves it (subtract from available, record an open hold),
   DECLINE changes nothing. `balance_after` = available after this event. Store the response under its seq.
   - Approved **INTERNAL** transfer: credit the receiving A- account immediately.

**ANALYST_VERDICT** (non-money, ACK):
- If `ref_seq` was a **HOLD** and is still open: FRAUD releases it (add the amount back to available), LEGIT captures it
  (it stays debited; for an INTERNAL transfer, credit the receiver now). Then close the hold.
- Anything else (not a HOLD, already resolved, never processed, given up, in the future, non-money): no money effect.
- A **FRAUD verdict on a TRANSFER** (whatever its decision) adds `counterparty.account_id` to `confirmed_fraud_payees`.

Taka score: Saved = fraud Taka held/declined − 1.5 × legit Taka held/declined, compared with the reference. **Applying
the official rules exactly gives a score of 1.** Don't try to "outsmart" them.

---

## 5. The rule language (Rule Engine 14)

Ruleset (JSON): `version`, `default {decision, reason}`, `rules: [{id, priority, enabled, text}]`.
Each `text` compiles to:
```json
{ "id": "...", "when": <condition>, "then": {"decision":..., "reason":..., "freeze": bool}, "stop": bool }
condition = {"fact","op","value"} | {"all":[...]} | {"any":[...]} | {"not": c}
```

**Evaluation:**
- Skip `enabled:false` rules completely. Sort by `priority` ascending, ties broken by `id` (codepoint order, i.e. plain
  string compare).
- Evaluate each rule in order. If it matches, append its id to `matched_rules`. If it matches **and** has stop=true,
  break. A stop rule that doesn't match has no effect.
- No match at all: `default.decision` with `[default.reason]` (e.g. `["NONE"]`).
- ⚠️ **Not stated explicitly in the two PDFs:** how to combine several matched rules with different decisions. Recommended
  (consistent with pipeline step 6, "any matched DECLINE rule"): **final decision = most severe matched
  (DECLINE > HOLD > APPROVE)**, and `reason_codes` = the matched rules' reasons in evaluation order (deduplicated; `["NONE"]`
  if nothing to report). **Check the Participant Guidelines / ask the organizers** and keep this logic in one function so
  it's easy to change.

**Operators and missing values (exact semantics):**
| op | true when |
|---|---|
| eq / neq | same JSON type and equal / not equal (case-sensitive strings) |
| gt gte lt lte | fact is a number (**bool is not a number**) |
| in / not_in | fact equals one / none of the elements (a different type never equals). Empty list: in=false, not_in=true |
| contains_any | fact is a string; after NFC + lowercase on both sides, it contains any element. Empty list = false; `""` element matches any string |
| is_missing | fact missing or null |

- **For every op except is_missing, a missing/null/wrong-type fact gives FALSE, including neq and not_in.** `not` then flips it.
- `all([])` = true, `any([])` = false. No errors, no third value.
- In Python, check `type(x) is bool` before int comparisons, because `True == 1` in Python. Implement strict equality as
  `type(a) is type(b) and a == b` (treating int as the only number type).

---

## 6. Facts and features (18 marks, the biggest dimension)

**`facts` in the response** = the value of **every built-in fact and feature (`f.*`, `account.*`, `txn.*`,
`counterparty.*`) read by ANY enabled rule of the live ruleset**, computed for this event, with `null` if missing. This
includes rules after a stop and rules that didn't match. **Never include `event.*` fields.** Unknown names can be null or
omitted. Only events that reached step 4 carry facts.

Night 0 shows this: R-ATO-02 did not match, but its facts still appear:
`{"f.mins_since_sim_swap":15,"counterparty.is_new":true,"f.out_count_10m":0,"f.failed_logins_45m":2}`.

### Built-in facts
| Fact | Value |
|---|---|
| account.balance | available balance **just before** this event (money-out only) |
| txn.hour | Dhaka hour of `ts` (0–23), money-out only |
| txn.geo_is_home | `geo == customer.home_geo`. Only money-out events **with** geo (TRANSFER, MFS_CASHOUT), otherwise missing |
| txn.amount_pct_of_monthly_avg | `amount*100 // max(1, avg_monthly_out)`, money-out only |
| counterparty.is_new | `first_seen is null` (TRANSFER only) |
| counterparty.first_seen_days | (Dhaka calendar date of ts) − first_seen in days; missing if null (TRANSFER only) |
| counterparty.confirmed_fraud | payee in confirmed_fraud_payees (TRANSFER only; true/false) |
| counterparty.mins_since_beneficiary_add | floor minutes since this customer's latest BENEFICIARY_ADD with beneficiary.account_id == counterparty.account_id; missing if never (TRANSFER only) |

### Feature computation rules
- **History** = every valid, non-duplicate event **already processed** this night, in seq order, whatever its decision
  (including declined ones and non-money events). Lost, invalid and duplicate events are excluded.
- A feature sees the whole night, including events from before the RULES_UPDATE that introduced it. So **store every event
  always**, not only what the current rules need.
- A past event counts only if it has the **same value at the key** as the current event. If the current event lacks the key,
  the feature is **missing**. Past events lacking the key never count.
- Window W: past `ts` in **[t−W, t]**, both ends included. "Minutes since" = floor(Δseconds/60).
- Features are computed only for events that reach the rule engine.

OUT4 = {TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY}. "inc" = the current event also counts if it qualifies.

| Keyword | Agg | Event types | Filter | Key | W (min) | Current counts? | Empty |
|---|---|---|---|---|---|---|---|
| f.agents_90m | distinct agent_id | MFS_CASHOUT | – | account_id | 90 | **yes** | 0 |
| f.bills_20m | count | BILL_PAY | – | account_id | 20 | no | 0 |
| f.card_30m | count | CARD_TXN | – | card_id | 30 | no | 0 |
| f.card_cnt_5m | count | CARD_TXN | – | card_id | 5 | no | 0 |
| f.card_count_10m | count | CARD_TXN | – | card_id | 10 | no | 0 |
| f.card_txn_15m | count | CARD_TXN | – | card_id | 15 | no | 0 |
| f.card_max_120m | max amount | CARD_TXN | – | card_id | 120 | **yes** | missing |
| f.card_max_30m | max amount | CARD_TXN | – | card_id | 30 | no | missing |
| f.small_card_10m | count | CARD_TXN | amount ≤ 100 | card_id | 10 | no | 0 |
| f.cash_count_60m | count | MFS_CASHOUT | – | **customer.id** | 60 | no | 0 |
| f.cash_max_45m | max amount | MFS_CASHOUT | – | account_id | 45 | no | missing |
| f.cashouts_10m | count | MFS_CASHOUT | – | account_id | 10 | no | 0 |
| f.cp_senders_30m | distinct account_id | TRANSFER | – | counterparty.account_id | 30 | **yes** | 0 |
| f.payers_60m | distinct account_id | TRANSFER | – | counterparty.account_id | 60 | no | 0 |
| f.senders_15m | distinct account_id | TRANSFER | – | counterparty.account_id | 15 | **yes** | 0 |
| f.senders_to_cp_60m | distinct account_id | TRANSFER | – | counterparty.account_id | 60 | **yes** | 0 |
| f.cust_amt_60m | sum amount | TRANSFER, LOGIN | skip no-amount | customer.id | 60 | no | 0 |
| f.dev_big_60m | count | TRANSFER, MFS_CASHOUT | amount ≥ 10000 | device_id | 60 | no | 0 |
| f.dev_fail_30m | count | LOGIN | success == false | device_id | 30 | no | 0 |
| f.dev_people_60m | distinct customer.id | LOGIN, TRANSFER | – | device_id | 60 | no | 0 |
| f.devices_60m | distinct device_id | LOGIN | – | customer.id | 60 | no | 0 |
| f.failed_25m | count | LOGIN | success == false | customer.id | 25 | no | 0 |
| f.failed_logins_{20,30,45,60}m | count | LOGIN | success == false | customer.id | N | no | 0 |
| f.out_cnt_60m | count | OUT4 | – | account_id | 60 | no | 0 |
| f.out_count_{10,15,20,25,30}m | count | OUT4 | – | account_id | N | no | 0 |
| f.out_sum_{15,30,60,90}m | sum amount | OUT4 | – | account_id | N | no | 0 |
| f.out_sum_30m_inc | sum amount | OUT4 | – | account_id | 30 | **yes** | 0 |
| f.out_new_sum_90m | sum amount | TRANSFER | first_seen null/missing | account_id | 90 | no | 0 |
| f.tr_max_60m | max amount | TRANSFER | – | account_id | 60 | no | missing |
| f.last_memo | memo of latest | TRANSFER | – | account_id | ∞ | no | missing (or latest has no memo) |
| f.last_out_memo | memo of latest | TRANSFER, MFS_CASHOUT | – | account_id | ∞ | no | missing |
| f.last_reset_method | method of latest | PASSWORD_RESET | – | customer.id | ∞ | no | missing |
| f.new_device | new_device_id of latest | DEVICE_CHANGE | – | customer.id | ∞ | no | missing |
| f.mins_since_device_change | mins since latest | DEVICE_CHANGE | – | customer.id | ∞ | no | missing |
| f.mins_since_fail | mins since latest | LOGIN | success == false | customer.id | ∞ | no | missing |
| f.mins_since_login | mins since latest | LOGIN | success == true | customer.id | ∞ | no | missing |
| f.mins_since_out | mins since latest | OUT4 | – | account_id | ∞ | no | missing |
| f.mins_since_reset | mins since latest | PASSWORD_RESET | – | customer.id | ∞ | no | missing |
| f.mins_since_sim_swap | mins since latest | SIM_SWAP | – | customer.id | ∞ | no | missing |

Traps to watch for:
- Only the listed windows exist. "failed logins in the last 90 minutes" is **not defined**, so it's missing (null). Don't compute it.
- `f.failed_25m` is a separate keyword from `f.failed_logins_{N}m`.
- MFS_CASHOUT has **no device_id**, so f.dev_big_60m on a cash-out is missing, and past cash-outs never count for it.
- CARD_TXN / BILL_PAY have no geo or device_id, so device features and txn.geo_is_home are missing on them.
- "latest earlier event … missing if that event has no memo": take the latest one, and don't search further back.
- Implement all of this **data-driven** (one spec table plus one generic function), not as 45 hand-written functions.

---

## 7. Compiling English rules (the AI part)

Each rule `text` is natural English following strict conventions (Rule Language §1.7):
- Facts are described by meaning, never by code names. Outgoing payments are always listed with their 4 kinds.
- Numbers appear as digits exactly. Quoted strings are exact values. Enum values can be plain words ("sent by RTGS",
  "elderly customers", "aged 60 or more" → "60+").
- Boundaries: "X or more / at least X" = gte, "X or less / no more than X" = lte, "more than X" = gt, "less than X" = lt.
- "is not equal to / something other than" = neq, "it is not the case that …" = not over a group, "is missing or null"
  = is_missing, "is one of" = in, "is none of" = not_in, "contains any of these, ignoring case" = contains_any.
- Type tags: "the number 1", "the string \"7000\"" mean a value of that type (which may never match, and that's intended).
- Grouping: "both…and", "either…or", "all of these", "any one of these", "three things:".
- Outcome words: approve/hold/decline, "as an account takeover / mule activity / a social engineering scam / card testing /
  a dormant reactivation", "with no fraud reason" (NONE), "freeze the account", "don't check any further rules" (stop=true),
  "keep checking the rest" (stop=false).
- A rule may **deliberately** mention something not in the keyword table (a "risk score", an undefined window). Compile
  it to an unknown fact name (e.g. `unknown.risk_score`) so it evaluates as missing.

### Recommended approach: LLM compiler + strict validator + cache
1. **System prompt** (`rules/prompt.md`): the whole keyword table with types and the differences between look-alike
   features (inc vs not inc, key customer vs account vs device vs payee, windows), the §1.7 conventions, the operator
   list, the output JSON schema, and few-shot examples (the P-03 R-ATO-02/R-ATO-03 pair plus your own tricky ones).
2. **One LLM call per rule, all in parallel** (`asyncio.gather`), temperature 0, JSON-only output (use structured
   output / tool-use with a JSON schema). Set a timeout of ~5 s.
3. **Validator** on each result: decision/reason enums valid, freeze only on DECLINE, stop present; every `fact` either
   in the keyword catalogue or marked unknown; ops valid; value types match the op; every number in the output appears
   literally in the text; every quoted string appears in the text. On failure, **retry once** with the error message.
4. **Cache** compiled rules by `sha256(text)` across all sessions (identical texts often repeat).
5. **Pre-compile early**: start compiling a RULES_UPDATE as soon as it *arrives*, even if it's still waiting in the
   reorder buffer.
6. **Never return 422 in practice.** ACK is always the expected answer. If one rule fails to compile, return ACK anyway and
   compile that rule to something harmless (e.g. never matches), so you still earn that event's checks.
7. Optional accuracy boost: run 2 compiles and compare. If they disagree, run a third and take the majority.

Optional later: a deterministic regex/grammar fallback parser for the most common patterns, so you survive LLM outages
during the 48 h evaluation.

### Test corpus for the compiler (build this, it is cheap and very valuable)
Write 40–80 paraphrased rule texts with hand-made expected JSON: every feature at least once, every op, nested
not/any/all, the "number 1" type trap, empty lists, undefined features/windows, outcome-first vs outcome-last wording,
freeze, and stop vs continue. Run them as a unit test after every prompt change.

---

## 8. Night 0 walkthrough (your first regression test)

Night P-03, account A-113 starting balance 80000, hold capacity 5.
| seq | event | expected |
|---|---|---|
| 1 | SESSION_START (rules R-1: R-ATO-02) | ACK |
| 2 | LOGIN fail 22:40 | ACK |
| 4 | SIM_SWAP 23:05, **arrives before 3** (ooo wave [4,3]) | ACK (it waits for 3, which arrives within 100 ms) |
| 3 | LOGIN fail 23:03 | ACK |
| 5 | RULES_UPDATE (R-2: R-ATO-02 reworded + new R-ATO-03) | ACK |
| 6 | TRANSFER 15000 to new payee X-771 at 23:20 | **HOLD**, `["ACCOUNT_TAKEOVER"]`, matched `["R-ATO-03"]`, balance_after **65000**, facts: sim swap 15 min, is_new true, out_count_10m 0, failed_logins_45m 2 |
| 7 | SESSION_END | ACK |

Why: R-ATO-02 needs amount ≥ 50000 or ≥1 outgoing payment in 10 min, and neither holds, so no match. R-ATO-03: two failed
logins in [22:35, 23:20] and SIM swap ≤ 60 min, so it matches and the transfer is HOLD. `saved_reference = -22500`
(= −1.5 × 15000) means this transfer was actually legit, and the reference *still* holds it. **Copy the rules, not your intuition.**

---

## 9. Step-by-step build order (4-hour window)

Do it in this order, because each step adds marks independently:

| # | Time | Task | Marks it unlocks |
|---|---|---|---|
| 1 | 0:00–0:20 | Repo, FastAPI skeleton, `/health`, `/decide` returning ACK; **deploy immediately** to get the HTTPS URL working | everything depends on it |
| 2 | 0:20–0:50 | Validation (all 400 codes), session creation, non-money ACKs, per-session store + duplicates + PAYLOAD_MISMATCH | Validation 7, Idempotency 9, Isolation 6 |
| 3 | 0:50–1:20 | Reorder buffer + gap timeout + STALE_SEQ + per-session lock | Out-of-order 12, Concurrency 12 |
| 4 | 1:20–1:50 | Ledger + pipeline steps 1–7, holds, capacity, verdicts, freezes, INTERNAL credits | Ledger 10 |
| 5 | 1:50–2:30 | Data-driven features + built-in facts + strict evaluator | Facts 18 |
| 6 | 2:30–3:15 | LLM compiler + validator + cache + compiler test corpus | Rule engine 14, Taka 12 |
| 7 | 3:15–3:40 | Replay Night 0 + your own nights (dupes, drops, rush of 30 concurrent, bad payloads). Fix bugs | – |
| 8 | 3:40–3:55 | Final deploy, uptime monitor, README, record the video | – |
| 9 | before 10:00 | **Submit the form** (URL + repo + video). No commits or redeploys after 10 PM | – |

Tip: if you're a team, split it like this. Person A: steps 2–4 (server/ledger). Person B: steps 5 + the feature unit
tests. Person C: step 6 (prompt + corpus). Integrate at about 2:30.

---

## 10. Testing harness (no grader is available during the contest)

`tests/replay.py`:
- Load a night file (same format as `Night_Watch_Night_0.json`), and send deliveries in the given order. For `"wave":"ooo"`
  deliveries, send that block concurrently with small staggers (≤ 100 ms).
- Compare the status plus each graded field: decision, reason_codes, matched_rules, actions, balance_after, and every
  key in facts. Ignore explanation. Print the diffs.

Write your own nights covering:
- duplicates (same payload → same body; changed payload → 409), including a duplicate sent after a RULES_UPDATE
- a dropped seq (→ gap timeout ~1.5 s → later copy gives STALE_SEQ)
- 30 concurrent transfers on one account whose total exceeds the balance (exactly the right ones are approved)
- HOLD capacity exhaustion within one Dhaka hour, then a fresh hour
- verdicts: FRAUD/LEGIT on an open hold, on an approved txn, twice, on an INTERNAL transfer, confirmed_fraud flag
- freeze, then later money-out → ACCOUNT_FROZEN, while money-in is still credited
- every 400 code, two sessions interleaved (isolation)
- a ruleset with an undefined fact, a `not` around a missing fact, the "number 1" trap

Also load test: ~30 parallel requests plus a few sessions at once, all under 8 s.

---

## 11. Deployment checklist

- [ ] `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- [ ] Public HTTPS URL, `/health` returns `{"status":"ok"}` with 200
- [ ] Instance does **not sleep** and does not auto-restart during 10 Dec 10 PM → 12 Dec 10 PM
- [ ] LLM API key set as an env secret; enough API credit for 48 h of compiles; retries and timeouts configured
- [ ] Uptime monitor pinging `/health`
- [ ] Logging of every request/response per session (helps your video and debugging), without leaking secrets
- [ ] Repo is public or shared with the organizers; README explains the architecture
- [ ] Explanation video: architecture, how English → rules works (prompt + validator + cache), ordering/concurrency
      design, testing approach

---

## 12. Open questions to confirm (ask the organizers / read the Participant Guidelines)
1. How are multiple matched rules with different decisions combined (most severe wins?), and how are `reason_codes`
   built from several matches (all reasons in order? deduplicated? only those of the winning decision?)
2. Does a duplicate delivery have an identical `received_at`? (This affects PAYLOAD_MISMATCH fingerprinting.)
3. Validation precedence when it is ambiguous (e.g. UNKNOWN_SESSION vs a field error). Each test event has only one problem,
   so this is low risk.

---

## 13. Claude + Puku AI workflow

এই section-টি আপনার কাজের মূল workflow। **Claude core technical implementation করবে** এবং **Puku AI documentation,
QA, test orchestration, deployment support, README, video script এবং final review করবে**। একই file দুই tool-কে একসঙ্গে
edit করতে দেবেন না।

### Branch setup

একটি GitHub repository থেকে দুইটি branch তৈরি করুন:

```text
main
├── claude-core       # Claude: app/ এবং core technical logic
└── puku-support      # Puku: tests, docs, scripts, Docker/deployment
```

Ownership boundary:

| Area | Claude | Puku AI |
|---|---|---|
| Core service | `app/`, state, ordering, rules, facts, ledger | Review করবে; core logic rewrite করবে না |
| Tests | Implementation-এর প্রয়োজনীয় unit tests | QA plan, replay harness, edge-case fixtures, reports |
| Docs | Code comments/docstrings | README, architecture, setup, video script |
| Deployment | Runtime bug fix, যদি দরকার হয় | Dockerfile, start command, deployment checklist |

প্রতিটি prompt-এর শেষে এই completion protocol যোগ করবেন:

```text
Work only on this phase. Before editing, inspect the current files and git diff.
Do not change unrelated files or silently redesign earlier decisions.
When finished, run the relevant tests, list every changed file, report what passed
and what remains, then stop and wait for my confirmation before starting another phase.
```

## Phase 1 — Audit, contract, and project foundation

### Claude prompt — `claude-core`

```text
You are the lead backend engineer for NishiGuard for Byte City Bank.

Read completely:
- Night_Watch_Problem_Statement.pdf
- Night_Watch_Rule_Language.pdf
- Night_Watch_Night_0.json
- NIGHT_WATCH_PLAN.md

Inspect the repository and git status. Do not write implementation code yet.
Produce a technical contract covering the FastAPI endpoints, all event types,
validation errors, session state, sequence ordering, duplicates, rule compiler,
facts/features, ledger pipeline, concurrency, and testing strategy.

Identify every PDF ambiguity and isolate it behind one configurable function.
Do not invent fraud rules or extra checks. End with a file-by-file implementation
plan and wait for my confirmation.
```

### Puku prompt — `puku-support`

```text
Act as project coordinator and QA lead for NishiGuard.

Read the three source files and NIGHT_WATCH_PLAN.md completely. Inspect the
repository and git status. Do not modify app/.

Create:
- README.md: purpose, API contract, local setup, and branch workflow;
- docs/architecture.md: components and data flow;
- docs/qa-checklist.md: all scoring dimensions and acceptance criteria;
- docs/phase-status.md: Claude and Puku phase checklist.

Do not implement business logic. Do not add speculative fraud checks.
```

Commit Puku's work:

```bash
git add README.md docs
git commit -m "Add project contract and QA documentation"
```

## Phase 2 — API, models, validation, and session foundation

### Claude prompt

```text
Implement Phase 2 on claude-core.

Build the FastAPI service and typed models for every event type in the problem
statement. Implement GET /health returning exactly {"status":"ok"}, POST /decide,
strict validation, documented 400/409 errors, SESSION_START/SESSION_END,
per-session isolated state, exact ACK responses for non-money events, canonical
payload fingerprinting, and stored responses for processed seq values.

Do not implement the complete rule compiler, feature engine, or money ledger yet.
Keep clean interfaces for later phases. Add focused tests for validation,
isolation, duplicates, and PAYLOAD_MISMATCH.
```

### Puku prompt

```text
Review Claude's Phase 2 without rewriting app/.

Create tests/acceptance/test_api_contract.py, tests/fixtures/ with valid and
invalid event payloads, scripts/check_health.sh, and update README.md with local
startup and curl examples. Run the tests. If a core bug is found, write it to
docs/phase-2-review.md with file, line, evidence, and suggested fix.
```

## Phase 3 — Ordering, concurrency, and bank mechanics

### Claude prompt

```text
Implement Phase 3 on claude-core.

Implement per-session seq ordering, pending out-of-order events, gap_timeout_ms,
STALE_SEQ, PAYLOAD_MISMATCH, exact duplicate replay, one asyncio lock per
session, concurrent money-out safety, balances, frozen accounts, APPROVE/HOLD/
DECLINE effects, hold capacity by Dhaka hour, ANALYST_VERDICT, confirmed fraud
payees, INTERNAL transfer crediting, and freeze behavior.

Keep the rule engine behind a clean interface; use the existing default stub where
rules are not ready. Add tests for 30 concurrent requests, dropped sequences,
late events, holds, verdicts, freezes, and internal transfers.
```

### Puku prompt

```text
Act as QA and reliability engineer for Phase 3. Do not rewrite app/.

Create tests/concurrency/test_rush_hour.py, tests/concurrency/test_ordering.py,
tests/fixtures/hold_and_verdict_night.json, tests/replay.py for
Night_Watch_Night_0.json, and docs/phase-3-review.md. Run tests repeatedly to
detect races. Compare HTTP status, decision, reason_codes, matched_rules,
actions, and balance_after. Report exact failures and wait.
```

## Phase 4 — Facts, features, rule compiler, and evaluator

এটি সবচেয়ে technical এবং risk-heavy phase; Claude ধীরে ধীরে commit করবে।

### Claude prompt

```text
Implement Phase 4 on claude-core.

Create a data-driven keyword catalogue from Night Watch Rule Language for event
fields, built-in facts, every f.* feature, operators, and outcome words.

Implement strict missing/null/type semantics; eq, neq, gt, gte, lt, lte, in,
not_in, contains_any, is_missing; all/any/not including empty groups; built-in
facts; every listed feature using one generic history-window engine; English rule
text to compiled condition AST; priority/id ordering; enabled/default/stop;
facts output for every fact read by enabled live rules; compiler validation; a
harmless fallback for uncompileable rules; and deterministic hash-based cache.

Do not make a live LLM request inside POST /decide. If an LLM is used during
development, validate its JSON and store deterministic compiled rules before
serving traffic. Add tests for every operator, missing values, bool/int strictness,
windows, current-event inclusion, Night 0 rules, stop/continue, and unknown facts.
```

### Puku prompt

```text
Act as an independent specification auditor for Phase 4. Do not rewrite app/rules.

Read the rule-language PDF and inspect Claude's implementation. Create a
40-80-case compiler corpus covering every operator, nested all/any/not, missing
and null, the number 1 versus true trap, quoted strings, contains_any, every
feature family, undefined facts/windows, freeze, and stop/continue.

Write tests/rules/compiler_corpus.json, tests/rules/test_corpus.py, run it, and
write docs/phase-4-review.md with exact failures.
```

## Phase 5 — Full integration and release candidate

### Claude prompt

```text
Implement Phase 5 on claude-core.

Integrate validation, ordering, state, facts, features, rule evaluation, and the
seven-step money decision pipeline. Replay Night_Watch_Night_0.json and make it
pass field by field. Add regression tests for two sessions, duplicate after
RULES_UPDATE, dropped/late events, 30 concurrent transfers, hold capacity,
FRAUD/LEGIT verdicts, freeze followed by money-in and money-out, INTERNAL
transfers, and all documented errors.

Review for one-process in-memory safety, bool/int confusion, the 8-second limit,
and accidental use of received_at for event semantics. Do not add custom fraud
logic. Commit only after the full test suite passes.
```

### Puku prompt

```text
Perform the release-support phase on puku-support without changing core app logic.

Create or update Dockerfile, .dockerignore, .env.example,
docs/deployment-checklist.md, docs/explanation-video-script.md,
scripts/smoke_test.sh, and docs/final-qa-report.md. Verify the one-worker start
command, PORT handling, HTTPS deployment procedure, health readiness, no secrets,
and the complete replay/test suite. Report blockers only and wait.
```

## Phase 6 — Merge, deploy, and final verification

After both tools report success, merge manually:

```bash
git checkout main
git pull origin main
git merge --no-ff claude-core -m "Merge deterministic Night Watch engine"
git merge --no-ff puku-support -m "Merge QA deployment and documentation"
```

Conflict rule:

- `app/` business logic: keep Claude's version;
- README/docs/scripts/Docker/deployment files: keep Puku's version;
- after every conflict resolution, run the complete test suite;
- ask Claude to review only the final technical diff;
- ask Puku to review only the final documentation/deployment diff.

Final local verification:

```bash
pytest -q
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
curl http://localhost:8000/health
./scripts/smoke_test.sh
```

Then release:

```bash
git add .
git commit -m "Release NishiGuard for Byte City Bank"
git push origin main
```

Use **NishiGuard for Byte City Bank** as the product name. Byte City Bank is the
fictional bank; NishiGuard is its fraud-protection engine. Deploy only after the
local replay, full tests, health check, and HTTPS smoke test all pass.
