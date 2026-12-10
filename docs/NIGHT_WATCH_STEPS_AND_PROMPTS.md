# Night Watch: Step-by-Step Build with Puku + Claude (10 steps, 10 prompts)

**Split of work**
- **Claude = the technical core.** Ordering and concurrency, the ledger and decision pipeline, facts and features, the English-rule
  compiler, and the final integration/bug-fixing. These parts decide most of the 100 marks.
- **Puku = everything else.** Project foundation, validation, keyword transcription, the replay tool, test nights, deployment,
  hardening, README, video script and submission.

**Files these prompts depend on (put them in the repo's `docs/` folder in Step 0):**
`NIGHT_WATCH_PLAN.md` (what to build), `CONTRACTS.md` (exact interfaces every part must follow), the 2 PDFs, and
`Night_Watch_Night_0.json`.

---

## How to work (read this once)

1. Do the steps **in order**: P1 → P2 → C1 → C2 → C3 → P3 → C4 → P4 → C5 → P5.
2. Paste the prompt for the step into Puku or Claude **exactly as written**. Each prompt is self-contained.
3. Every prompt ends with a **REPORT** the AI must give. **Do not move on** until you have checked the step's
   ✅ *Gate* (a few commands you run yourself). If the gate fails, paste the **Fix prompt** (at the bottom) to the
   same AI.
4. Git: before each step, `git checkout -b <branch>` (the branch name is in the step). After the gate passes:
   `git checkout main && git merge <branch> && git push`. Merging is simple because every part owns different files
   (see CONTRACTS.md §1).
5. If you are short on time, C2 and C3 can run **at the same time** in two windows (they own different files), and
   so can P3 and C4.

| Step | Who | Branch | What | Marks it unlocks | Time |
|---|---|---|---|---|---|
| 0 | You | main | Create repo, copy docs | – | 5 min |
| 1 | Puku | part-p1-foundation | Skeleton, HTTP layer, validation, state, stubs | Validation 7 | 25 min |
| 2 | Puku | part-p2-keywords-replay | Keyword catalogue, Night-0 overrides, replay tool, first deploy | (enables testing) | 25 min |
| 3 | Claude | part-c1-session | Ordering, duplicates, gap timeout, concurrency | Out-of-order 12, Concurrency 12, Idempotency 9, Isolation 6 | 25 min |
| 4 | Claude | part-c2-pipeline | Rule evaluator + ledger + decision pipeline | Rule engine 14, Ledger 10 | 30 min |
| 5 | Claude | part-c3-features | Facts & all features | Facts 18 | 30 min |
| 6 | Puku | part-p3-test-nights | Hand-written test nights + run them, bug list | (quality) | 25 min |
| 7 | Claude | part-c4-compiler | English → rules compiler (LLM + validator + cache) | Rule engine, Taka 12 | 35 min |
| 8 | Puku | part-p4-deploy | Production deploy, logging, hardening, load test | Reliability | 20 min |
| 9 | Claude | part-c5-integration | Full review, fix all failing tests, timing | everything | 25 min |
| 10 | Puku | part-p5-submit | README, video script, final checklist, submit | Tie-break | 15 min |

Total is about 4 h. Start deploying early (Step 2) and **submit before 10:00 PM**.

---

## Step 0: You (5 min)

```bash
mkdir night-watch && cd night-watch && git init
mkdir docs
cp "/Users/tawfique/Documents/ruet hacathon/problemsert/problem_set/"* docs/
git add . && git commit -m "Add problem docs, plan and contracts"
```
Create a GitHub repo, `git remote add origin ...`, then `git push -u origin main`.
Have ready: an LLM API key (for Step 7) and a hosting account that does **not sleep** (Railway / Fly.io / Koyeb / VPS).

---

## Step 1: PUKU, Part P1: Foundation

```
You are building part P1 of "Night Watch", a hackathon project: a real-time bank fraud rule-engine HTTP
service in Python 3.12 + FastAPI. Other AI agents build the other parts against FIXED interfaces, so you
must follow the contracts exactly.

READ FIRST (in this repo):
- docs/CONTRACTS.md  (the binding interfaces: file names, function signatures, dataclasses)
- docs/NIGHT_WATCH_PLAN.md  sections 0, 1, 2 (API contract, error codes, required fields per type)
- docs/Night_Watch_Problem_Statement.pdf sections 5, 7, 8 (request/response schema, errors)

YOUR TASK: create the project foundation so the server runs end-to-end with stubs.

FILES YOU OWN (create them):
app/__init__.py, app/main.py, app/errors.py, app/constants.py, app/timeutil.py, app/validation.py,
app/state.py, app/rules/__init__.py, app/rules/types.py,
STUBS (other parts replace them later, keep the exact signatures from CONTRACTS.md):
app/session.py, app/pipeline.py, app/facts.py, app/rules/compiler.py,
plus requirements.txt, .gitignore (.env, __pycache__, .venv), .env.example, Procfile, Dockerfile,
tests/test_validation.py.

REQUIREMENTS:
1. main.py: GET /health -> 200 {"status":"ok"}. POST /decide -> read raw bytes, validation.parse_body,
   validation.validate_event, then `await session.manager.handle(ev)`, and return JSONResponse(body, status).
   Catch ApiError -> {"error": code} with its status. Catch any other exception -> log the traceback, return 500.
2. errors.py, constants.py, timeutil.py, state.py, rules/types.py: exactly as in CONTRACTS.md §2-4, §6-7.
   timeutil.parse_ts must accept ONLY "YYYY-MM-DDTHH:MM:SS+06:00" (regex + real date parse).
3. validation.py:
   - parse_body: invalid JSON or not a JSON object -> ApiError(400,"MALFORMED_JSON").
   - validate_event, check in this order:
     a) envelope: session_id (non-empty str), seq (int >= 1, bool is NOT int), type (str), ts, received_at.
        Absent or null -> MISSING_FIELD; wrong type/format -> INVALID_FIELD.
     b) type not in EVENT_TYPES -> UNKNOWN_TYPE.
     c) type-specific required fields (table in NIGHT_WATCH_PLAN.md §2) and the customer block
        (id, segment, age_band, account_age_days, last_active_days, avg_monthly_out, home_geo).
        Absent/null -> MISSING_FIELD. Wrong type or impossible value -> INVALID_FIELD: amount must be int > 0,
        rail in RAILS, entry_mode in ENTRY_MODES, verdict in VERDICTS, segment/age_band enums, success must be bool,
        ref_seq int >= 1, ints must not be bools, strings must be str.
        memo: may be absent or null; if present and not null it must be a str.
        counterparty.first_seen: the KEY must exist (absent -> MISSING_FIELD) but null is allowed;
        if not null it must be a strict YYYY-MM-DD date.
        SESSION_START config: night_start, night_end (ts), hold_capacity_per_hour (int >= 0),
        gap_timeout_ms (int > 0), accounts (list of {account_id str, customer_id str, balance int >= 0}),
        rules (object with version, default{decision,reason}, rules[list of {id,priority,enabled,text}]).
        RULES_UPDATE: rules (same shape).
     Ignore unknown extra fields.
   - validate_accounts(ev, state): for money events (constants.MONEY), account_id must be in state.accounts,
     and for TRANSFER with rail INTERNAL, counterparty.account_id must also be in state.accounts,
     else ApiError(400,"UNKNOWN_ACCOUNT").
4. STUBS (so the app runs now):
   - rules/compiler.py: async compile_ruleset(ruleset_json) returns a CompiledRuleset with the JSON's version
     and default, and every rule compiled to when={"any": []} (never matches); BUT if `from app.rules.overrides import
     OVERRIDES` succeeds and the rule text is a key in it, use that compiled form. precompile() does nothing.
     (P2 creates overrides.py; guard the import with try/except ImportError.)
   - pipeline.py: start_session builds SessionState from config (accounts -> Account with available = balance),
     ruleset = await compile_ruleset(config["rules"]), returns (state, 200, ack_body()).
     process_event returns (200, ack_body()) for now and appends a HistEntry.
   - facts.py: get_fact returns None.
   - session.py: SessionManager.handle: SESSION_START creates the session (dict by session_id; if the session already
     exists, return the stored response for seq 1); unknown session -> ApiError(400,"UNKNOWN_SESSION");
     call validation.validate_accounts; otherwise call pipeline.process_event directly (no ordering yet).
5. requirements.txt: fastapi, uvicorn[standard], httpx, pytest, pytest-asyncio, anthropic.
   Procfile: `web: uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`. Matching Dockerfile.
6. tests/test_validation.py: at least 25 tests covering every 400 code and every type (use FastAPI TestClient
   or call the functions directly). Build valid events from docs/Night_Watch_Night_0.json.

DO NOT: implement ordering, ledger, features or rule compiling (other parts do this). Do not rename anything
in CONTRACTS.md.

ACCEPTANCE:
- `uvicorn app.main:app --port 8000` starts; `curl localhost:8000/health` -> {"status":"ok"}.
- POSTing seq 1 of Night 0 -> 200 ACK. POSTing {"bad json" -> 400 MALFORMED_JSON.
- `pytest -q` passes.

REPORT (end your answer with exactly this):
1. Files created (list). 2. Any deviation from CONTRACTS.md (should be "none"). 3. Commands to run and
expected output. 4. pytest result line. 5. Open questions.
```

✅ **Gate 1:** `pip install -r requirements.txt && pytest -q` passes; the server starts; `/health` works; Night 0 seq 1 gets ACK; bad JSON gets 400.

---

## Step 2: PUKU, Part P2: Keyword catalogue, Night-0 overrides, replay tool, first deploy

```
You are building part P2 of "Night Watch". Part P1 (foundation) is already in this repo.

READ FIRST: docs/CONTRACTS.md (§1, §8, §11), docs/NIGHT_WATCH_PLAN.md (§6, §8, §10),
docs/Night_Watch_Rule_Language.pdf §1.5, §1.7 and §2 (the keyword table), docs/Night_Watch_Night_0.json.

FILES YOU OWN: app/rules/keywords.py, app/rules/overrides.py, tools/replay.py, tests/test_keywords.py.

TASK A: app/rules/keywords.py
- Implement `Keyword` and `KEYWORDS` exactly as in CONTRACTS.md §8, plus `is_known(name)`.
- Transcribe EVERY keyword from the Rule Language PDF §2 and §1.5:
  * all event.* fields (event.type, event.amount, event.account_id, event.customer.id ... event.verdict)
    with kind="event";
  * built-ins account.balance, txn.hour, txn.geo_is_home, txn.amount_pct_of_monthly_avg,
    counterparty.is_new, counterparty.first_seen_days, counterparty.confirmed_fraud,
    counterparty.mins_since_beneficiary_add, with kind="builtin";
  * every feature f.* with kind="feature". EXPAND templates: f.failed_logins_{20,30,45,60}m,
    f.out_count_{10,15,20,25,30}m, f.out_sum_{15,30,60,90}m. Note f.failed_25m, f.out_cnt_60m and
    f.out_sum_30m_inc are separate keywords.
  * description = the PDF's meaning text, copied word for word (it is used inside an LLM prompt later).
  * type: int / bool / str / date.
- Also export OUTCOME_WORDS (decision/reason/freeze/stop phrases from the last table of §2).

TASK B: app/rules/overrides.py
- OVERRIDES: dict[str, dict] mapping the EXACT text of each rule in Night 0 (R-1's R-ATO-02 in SESSION_START,
  and R-2's R-ATO-02 and R-ATO-03 in RULES_UPDATE seq 5) to its compiled form
  {"when": ..., "decision": ..., "reason": ..., "freeze": bool, "stop": bool}, using the compiled JSON printed
  in Rule Language §1.7 (R-1's R-ATO-02 compiles to the same thing as R-2's).

TASK C: tools/replay.py (CLI: python tools/replay.py <night.json> --base http://localhost:8000 [--session-suffix X])
- Load the night file (Night-0 format: "deliveries": [{event, wave, block?, status, body}]).
- Optionally rewrite session_id with a suffix so the same night can be replayed many times.
- Send deliveries in file order. Consecutive deliveries with wave "ooo" and the same "block" are one wave:
  send them CONCURRENTLY, in the listed order, with 30-80 ms staggers (asyncio + httpx). Everything else is sent
  one at a time, waiting for each response.
- Compare each response with the expected one: status; and for 200 bodies, the fields decision, reason_codes,
  matched_rules, actions, balance_after, plus EACH key of expected facts separately. For errors, compare the
  error code. Ignore explanation.
- Print a per-seq PASS/FAIL table with diffs and a final score "checks passed / total". Exit code 1 if anything fails.
- Also support --dup (send every event twice, checking that the second answer equals the first) and
  --shuffle-window N (randomly reorder within windows of N, not seq 1).

TASK D: first deploy
- Deploy the current app to the chosen host (Railway / Fly.io / Koyeb / VPS). One worker, no sleeping.
- Write the public base URL into README.md (create it, a short stub is fine).

TESTS: tests/test_keywords.py checks that KEYWORDS has every expanded feature name, that is_known works,
and that every override's facts are known keywords.

ACCEPTANCE: `python tools/replay.py docs/Night_Watch_Night_0.json` runs against the local server and prints
the table (failures are EXPECTED now for seq 6, because the pipeline is a stub). https://<url>/health returns ok.

REPORT: 1. Files. 2. Number of keywords per kind. 3. Replay output (summary line). 4. Public URL.
5. Deviations from CONTRACTS.md (should be none). 6. Open questions.
```

✅ **Gate 2:** `pytest -q` passes; the replay tool runs and shows seq 6 failing (expected at this stage); the public `/health` URL works.

---

## Step 3: CLAUDE, Part C1: Session manager (ordering, duplicates, concurrency)

```
You are implementing part C1 of "Night Watch" (hackathon, Python 3.12 / FastAPI, single process, asyncio).
Parts P1 and P2 exist in this repo. Other parts are built against fixed interfaces.

READ FIRST: docs/CONTRACTS.md (all of it, especially §13), docs/NIGHT_WATCH_PLAN.md §3,
docs/Night_Watch_Problem_Statement.pdf §5.1, §6, §6.2, §8.4. Then read app/session.py (stub), app/main.py,
app/validation.py and app/pipeline.py (stub) to see how you are called.

YOU OWN: app/session.py (replace the stub), tests/test_session.py. Do not edit other files; if you must,
keep it minimal and list it in your report.

IMPLEMENT `SessionManager.handle(event) -> (status, body)` and module singleton `manager`:
1. SESSION_START: create the session through `pipeline.start_session(event)`. A duplicate SESSION_START
   for an existing session follows the normal duplicate rules for seq 1.
2. Unknown session (no SESSION_START seen) -> ApiError(400,"UNKNOWN_SESSION").
3. validation.validate_accounts(event, state) (400 UNKNOWN_ACCOUNT). Invalid events are never stored and never
   take their seq's turn.
4. Per session: next_seq (starts at 2 after SESSION_START), responses {seq: (fingerprint, status, body)},
   given_up set, buffer {seq: (fingerprint, event, future)}, one asyncio.Lock.
   Fingerprint = canonical JSON (sort_keys, compact) of the event WITHOUT "received_at".
5. Seq already answered: same fingerprint -> return the stored (status, body) (a deep copy). Different ->
   409 PAYLOAD_MISMATCH. This holds forever, even after the rules change.
6. Seq in given_up, or seq < next_seq and not answered -> 409 STALE_SEQ.
7. Seq already in the buffer: same fingerprint -> await the same future; different -> 409 PAYLOAD_MISMATCH.
8. Seq == next_seq: process it (await pipeline.process_event under the session lock), store the response,
   advance, then drain: while next_seq is buffered, process it, resolve its future, advance.
9. Seq > next_seq: buffer it and await its future. Gap timeout = config.gap_timeout_ms, counted from when the
   earliest currently-blocked event arrived. When it expires and the gap is still open, add every missing
   seq below the lowest buffered seq to given_up, set next_seq to that lowest buffered seq, and drain.
   A new gap after that starts a new timer. Never wait forever; every request must finish well under 8 s.
10. A 422 response (COMPILATION_FAILED) from the pipeline DOES take its seq's turn and is stored like any
    other response.
11. If pipeline.process_event raises, log it, store and return 500 for that seq, and keep the night moving (advance).
12. Sessions are fully isolated. Many sessions run concurrently; never use a global lock around processing.
13. Optional: precompile hook. When a RULES_UPDATE arrives (even if buffered), call
    compiler.precompile(event["rules"]) immediately (cheap, fire-and-forget).

TESTS (tests/test_session.py, pytest-asyncio; monkeypatch pipeline.process_event with a fake that records the
order of seqs it receives):
- in-order processing; out-of-order [4,3] gives processing order 3,4 and both get answers;
- duplicate returns an identical body; changed payload gives 409; duplicate with only a different received_at is
  still a duplicate;
- dropped seq: after ~gap_timeout, later events are processed; a late copy of the dropped seq gives 409 STALE_SEQ;
- 30 concurrent requests in one session are processed strictly in seq order, exactly once each;
- two sessions are interleaved without interference; unknown session gives 400.
Use a small gap_timeout_ms (e.g. 200) in tests.

ACCEPTANCE: pytest -q passes; tools/replay.py on Night 0 still runs (seq 6 can still fail until C2/C3);
`python tools/replay.py docs/Night_Watch_Night_0.json --dup` shows every duplicate equal to its first answer.

REPORT: 1. Design summary (5-8 lines). 2. Files changed. 3. Test results. 4. Edge cases you were unsure about.
```

✅ **Gate 3:** `pytest -q` passes; the replay with `--dup` and `--shuffle-window 3` shows no ordering or duplicate failures.

---

## Step 4: CLAUDE, Part C2: Rule evaluator + ledger + decision pipeline

```
You are implementing part C2 of "Night Watch". Parts P1, P2 and C1 exist in this repo.

READ FIRST: docs/CONTRACTS.md (§6, §7, §10, §12, §15), docs/NIGHT_WATCH_PLAN.md §4 and §5,
docs/Night_Watch_Problem_Statement.pdf §8.1-8.3 and §10 (bank mechanics), and docs/Night_Watch_Rule_Language.pdf
§1.1-1.4 and §1.8. Look at app/state.py, app/rules/types.py, and app/facts.py (a stub returning None; part C3
implements it in parallel, so only call get_fact through its signature).

YOU OWN: app/rules/evaluator.py, app/pipeline.py (replace the stub), tests/test_evaluator.py, tests/test_pipeline.py.

A) evaluator.py
- evaluate(cond, get): leaf {"fact","op","value"}:
  eq/neq: same JSON type and equal / not equal (bool is never int; int vs float are not an issue, all numbers are ints).
  gt/gte/lt/lte: fact must be int (not bool) and value int.
  in/not_in: value is a list; a type-different element never equals; empty list: in=False, not_in=True.
  contains_any: fact must be str; NFC-normalize and lower-case both sides; substring of any element;
  an empty list gives False; "" matches any present string; non-string elements are ignored.
  is_missing: fact is None.
  EVERY op except is_missing gives False when the fact is None or has the wrong type (including neq and not_in).
  all([])=True, any([])=False, not flips. Never raise: any unexpected shape evaluates to False.
- facts_read(ruleset): fact names used by ENABLED rules (walk the condition trees), excluding names that start with
  "event.", deduplicated, in rule evaluation order and then first appearance.
- run_rules(ruleset, get): enabled rules sorted by (priority, id). For each matching rule, append its id to
  matched_rules and remember it; if it has stop=True, break. No match -> decision = default_decision,
  reason_codes = [default_reason].
  With matches -> decision = the most severe matched decision (DECLINE > HOLD > APPROVE);
  reason_codes = the reasons of the matched rules, in order, deduplicated, with "NONE" dropped if any other
  reason exists (["NONE"] if nothing else). freeze = any matched DECLINE rule with freeze=True.
  Put this combination logic in ONE small function `combine(matched, default)` with a clear comment, because the
  spec does not state it explicitly and it may need changing.

B) pipeline.py
- start_session(event): build SessionState (Account.available = opening balance) and ruleset = await
  compiler.compile_ruleset(config["rules"]). If ruleset.ok is False return 422 {"error":"COMPILATION_FAILED"}
  (the night still exists, with only the default ruleset). Otherwise 200 ack_body(). Append a HistEntry.
- process_event(state, event): parse ts once (timeutil.parse_ts) and dispatch on type:
  * RULES_UPDATE: new = await compile_ruleset(event["rules"]); if ok, replace state.ruleset and return ACK; else
    keep the old ruleset and return 422.
  * Non-money types: ACK. ANALYST_VERDICT effects (Problem Statement §10.4): if ref_seq is an open Hold:
    FRAUD releases it (available += amount), LEGIT captures it (and for an INTERNAL transfer credits the receiver
    account's available); close the hold. Otherwise no money effect. Separately, if the referenced processed event
    is a TRANSFER and the verdict is FRAUD, add its counterparty.account_id to confirmed_fraud_payees.
    (Find the referenced event in state.history by seq.)
  * Money in: available += amount (even if frozen). APPROVE, ["NONE"], matched [], actions [], balance_after.
  * Money out, steps in order: frozen -> DECLINE ["ACCOUNT_FROZEN"]; available < amount -> DECLINE
    ["INSUFFICIENT_FUNDS"] (both with matched [], actions [], balance_after, explanation, no facts);
    otherwise get = lambda n: facts.get_fact(n, event, state); compute facts = {n: get(n) for n in facts_read}
    BEFORE any state change; result = run_rules; hold capacity: if HOLD and
    hold_count_by_hour[hour_bucket(ts)] >= config.hold_capacity_per_hour -> APPROVE with
    ["HOLD_CAPACITY_EXCEEDED"] (matched unchanged); else a final HOLD increments the count.
    Freeze: final DECLINE and result.freeze -> actions [{"type":"FREEZE","account_id":acc}], account.frozen=True.
    Apply: APPROVE debits (an INTERNAL transfer also credits the receiver immediately); HOLD debits available and
    records Hold(seq, ...); DECLINE does nothing. Record money_decisions[seq].
  * Body for money events: decision, reason_codes, matched_rules, actions, balance_after (=available after),
    facts (only when the rules ran), explanation (short text: decision, rule ids, facts, like Night 0's).
  * Always append HistEntry(seq, type, dt, event) at the END (after the facts were computed).

TESTS: tests/test_evaluator.py with 40+ cases (every op, missing/None, bool vs int, NFC + case folding, empty lists,
nested not/any/all, stop semantics, priority ties broken by id, disabled rules, facts_read).
tests/test_pipeline.py: ledger scenarios with a fake get_fact (monkeypatch facts.get_fact): approve/hold/decline,
insufficient funds, freeze then later declined, money-in into a frozen account, hold capacity per Dhaka hour,
FRAUD/LEGIT verdicts incl. INTERNAL, repeated verdict, verdict on a non-hold, confirmed_fraud set.

ACCEPTANCE: pytest -q passes. With the P2 overrides, replay of Night 0 passes everything except the
facts values (C3 not merged yet), or everything if C3 is already merged.

REPORT: 1. Files. 2. Your combine() rule and why. 3. Test counts. 4. Uncertain spec points.
```

✅ **Gate 4:** `pytest -q` passes. The Night 0 replay passes decision, matched_rules, reason codes and `balance_after=65000` on seq 6 (facts may still be null until C3).

---

## Step 5: CLAUDE, Part C3: Facts & features

```
You are implementing part C3 of "Night Watch". Parts P1, P2, C1 and C2 exist in this repo (C2 may be in
progress in parallel; only rely on CONTRACTS.md interfaces).

READ FIRST: docs/CONTRACTS.md (§6, §8, §9), docs/NIGHT_WATCH_PLAN.md §6 (the full feature table and its traps),
docs/Night_Watch_Rule_Language.pdf §1.5, §1.6 and §2 (the authoritative definitions; if the plan and the PDF
differ, the PDF wins). Look at app/rules/keywords.py and app/state.py.

YOU OWN: app/facts.py (replace the stub), app/features.py, tests/test_features.py, tests/test_facts.py.

IMPLEMENT get_fact(name, event, state) -> value or None:
1. "event.<path>": walk the dotted path in the CURRENT event dict; absent or null -> None; "" is present.
2. Built-ins (Rule Language §1.5):
   account.balance = state.accounts[event.account_id].available (money-out only; called before the money effect);
   txn.hour = Dhaka hour of ts (money-out only); txn.geo_is_home = event.geo == customer.home_geo, only for
   money-out events that carry geo (otherwise None); txn.amount_pct_of_monthly_avg = amount*100 // max(1, avg_monthly_out)
   (money-out only); counterparty.is_new = first_seen is None (TRANSFER only);
   counterparty.first_seen_days = (dhaka_date(ts) - parse_date(first_seen)).days, None if null (TRANSFER only);
   counterparty.confirmed_fraud = payee in state.confirmed_fraud_payees (TRANSFER only, True/False);
   counterparty.mins_since_beneficiary_add = floor minutes since this customer's LATEST BENEFICIARY_ADD in
   history whose beneficiary.account_id == counterparty.account_id, None if never (TRANSFER only).
3. Features f.*: implement in features.py as a DATA-DRIVEN spec table + one generic engine, not 45 functions.
   Spec fields: agg (count | sum | max | distinct | last_value | mins_since), types (set), key (path such as
   "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"), filter (optional predicate),
   window_min (None = unlimited), include_current (bool), value_path (for sum/max/distinct/last_value),
   empty (0 or None).
   Semantics (all from Rule Language §1.6):
   - candidates = state.history (processed, valid, non-duplicate events, in seq order; the current event is NOT in it).
   - If the CURRENT event has no value at the key -> None (missing). Past events lacking the key never count.
   - Window: past dt in [t - W, t], both ends included.
   - include_current: also count the current event if its type is in types and it passes the filter.
   - sum skips events without amount. distinct compares values with type (so 1 and "1" differ).
   - last_value: take the LATEST matching event only; if it lacks the field -> None (do not look further back).
   - mins_since: floor minutes from the latest matching event to now; None if none.
   - Unknown names (not in the spec table) -> None. Undefined windows (e.g. f.failed_logins_90m) -> None.
   Fill the table for EVERY feature in docs/NIGHT_WATCH_PLAN.md §6 (expanded templates included), and check each
   row against the PDF wording ("The current event also counts" only for f.agents_90m, f.card_max_120m,
   f.cp_senders_30m, f.senders_15m, f.senders_to_cp_60m, f.out_sum_30m_inc).
   Traps: MFS_CASHOUT and CARD_TXN have no device_id; CARD_TXN/BILL_PAY have no geo; f.cash_count_60m is keyed by
   customer.id; f.out_new_sum_90m counts transfers whose first_seen is missing or null.
4. Add a self-check: every f.* name in keywords.KEYWORDS must have a spec row (assert in a test).

TESTS: tests/test_features.py with a hand-built history covering every feature: window edges (exactly W minutes
-> counted, W+1 -> not), include_current on/off, missing key on the current event, last_value with no memo,
different card/device/customer isolation, distinct counts. tests/test_facts.py covers the built-ins, including
first_seen_days across midnight in Dhaka time and mins_since_beneficiary_add.
Night 0 check: at seq 6, f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2.

ACCEPTANCE: pytest -q passes; `python tools/replay.py docs/Night_Watch_Night_0.json` = 100% PASS (with the
P2 overrides standing in for the compiler).

REPORT: 1. Files. 2. The spec table (as a compact list). 3. Test counts. 4. Any keyword whose PDF wording you
found ambiguous and how you resolved it.
```

✅ **Gate 5:** `pytest -q` passes and **Night 0 replay passes 100%**. This is the first big milestone, so merge and redeploy.

---

## Step 6: PUKU, Part P3: Hand-written test nights + bug list

```
You are building part P3 of "Night Watch": a set of test nights. The engine (ordering, ledger, pipeline,
features) is already implemented; the English-rule compiler is NOT yet (only rule texts present in
app/rules/overrides.py compile correctly).

READ FIRST: docs/NIGHT_WATCH_PLAN.md (§2-§6, §8, §10), docs/Night_Watch_Problem_Statement.pdf §6-§10,
docs/Night_Watch_Night_0.json (the file format), tools/replay.py, app/rules/overrides.py.

YOU OWN: tests/nights/*.json, app/rules/overrides.py (you may ADD entries), tests/NIGHTS_README.md.

TASK: write 8-10 small nights (5-25 events each) in exactly the Night-0 format, each with the expected status
and body for every delivery, worked out BY HAND from the spec (not by running the server). For every rule text
you use, add its compiled form to overrides.py (so the engine can run before the compiler exists).
Required nights:
 1. dup_and_mismatch: duplicates (same payload → same body; only received_at changed → same body);
    a changed payload → 409 PAYLOAD_MISMATCH.
 2. ooo_waves: several out-of-order waves (wave "ooo", same block) such as [5,4,3] and [8,7].
 3. dropped_seq: one seq never sent, later its copy sent 4+ s after → 409 STALE_SEQ (add "sleep_ms" support to
    replay.py: a delivery field telling the tool to wait before sending).
 4. rush_hour: 25 transfers on one account sent concurrently whose total exceeds the balance → the correct ones
    APPROVE, the rest INSUFFICIENT_FUNDS, with exact balance_after values.
 5. hold_capacity: a capacity of 2 per hour; 3 HOLD-rule hits in one Dhaka hour → the 3rd becomes APPROVE
    ["HOLD_CAPACITY_EXCEEDED"]; a new hour resets.
 6. verdicts: FRAUD and LEGIT on open holds, INTERNAL transfer hold + LEGIT credits the receiver, a repeated
    verdict, a verdict on an approved txn, confirmed_fraud used by a later rule.
 7. freeze: a DECLINE rule with freeze → FREEZE action; a later money-out → ACCOUNT_FROZEN; a salary into the
    frozen account is still credited.
 8. validation: one event for each 400 code, then the valid version of the same seq.
 9. features_mix: rules reading card, cash-out, device and payee features plus built-ins, with a RULES_UPDATE that
    introduces a feature counting events from before the update.
10. isolation: two sessions with the same customer/account ids interleaved.
Then run every night: `python tools/replay.py tests/nights/<n>.json` against the local server.

OUTPUT: tests/NIGHTS_README.md with a table (night, what it tests, result), and a BUG LIST: for each failing
check, give the night, seq, field, expected, got, and your reasoning for why the expected value is right per the spec
(cite the section). Do NOT change app code other than overrides.py and replay.py.

REPORT: 1. Nights created. 2. Pass/fail summary per night. 3. The bug list (I will hand it to Claude).
```

✅ **Gate 6:** the nights exist and the replay runs on all of them. Save the **bug list** for Step 9 (or use the Fix prompt with Claude right away for serious bugs).

---

## Step 7: CLAUDE, Part C4: English-rule compiler

```
You are implementing part C4 of "Night Watch": compiling the risk desk's spoken-English rules into exact
rules. Everything else already works (Night 0 passes using hand-written overrides).

READ FIRST: docs/CONTRACTS.md (§7, §8, §11), docs/NIGHT_WATCH_PLAN.md §5 and §7,
docs/Night_Watch_Rule_Language.pdf §1 completely (especially §1.7 "How the desk speaks" and §1.8) and §2.
Look at app/rules/keywords.py (KEYWORDS with verbatim descriptions), app/rules/overrides.py, app/rules/types.py,
and app/rules/compiler.py (the stub).

YOU OWN: app/rules/compiler.py, app/rules/prompt.md, tests/compiler_cases.json, tests/test_compiler.py.

REQUIREMENTS
1. compile_ruleset(ruleset_json) -> CompiledRuleset, never raises, total time < 6 s (the 8 s HTTP limit
   includes this). Copy id/priority/enabled from JSON; compile each rule's text to
   {when, decision, reason, freeze, stop}.
2. Lookup order per rule text: in-memory cache (sha256 of text) → overrides.OVERRIDES → LLM.
   precompile(ruleset_json) starts the compiles as background tasks keyed by text hash, so a later
   compile_ruleset awaits the same task (no double calls).
3. LLM: Anthropic API (env ANTHROPIC_API_KEY, model from env COMPILER_MODEL, default "claude-sonnet-5-5";
   check the current SDK docs for the right structured-output / tool-use call). Temperature 0. One call per rule,
   all rules in parallel (asyncio.gather), per-call timeout ~5 s, output forced to a JSON schema.
4. prompt.md (the system prompt) must include: the full keyword list with types and verbatim descriptions
   (generate it from KEYWORDS at startup, not by hand), the condition grammar and operators, ALL §1.7 conventions
   (boundary words, neq/not/is_missing phrasing, lists, type tags like "the number 1" / "the string \"7000\"",
   grouping words, outcome words, "outgoing payments" = the 4 kinds), the rule that anything not in the table
   (e.g. "risk score", undefined windows such as failed logins in 90 minutes) must compile to a fact named
   "unknown.<short_name>", and few-shot examples: the Night 0 rules (§1.7) plus 6-8 of your own tricky ones.
   Emphasize distinguishing look-alike features: window lengths, "the current event also counts" variants
   (senders_15m vs payers_60m), keys (same account vs same customer vs same card/device/payee).
5. Validator (after each LLM answer): decision in DECISIONS, reason in REASONS, freeze only true with DECLINE,
   stop is bool, tree depth ≤ 5, ops valid, every fact is_known() or starts with "unknown.", value types fit the
   op (in/not_in/contains_any need lists; gt.. need ints), every integer in the output appears in the text,
   every string value appears in the text (enum values excepted, e.g. "60+", "RTGS", "ELDERLY").
   On failure: retry ONCE with the validator errors appended. Still failing: compile that rule to
   when={"any": []} (never matches) and log loudly. Always return ok=True (an ACK earns that event's checks;
   422 never does). Set ok=False only if the whole ruleset JSON is unusable.
6. Optional if time allows: run 2 compiles in parallel and compare canonical JSON; if they differ, run a 3rd and take
   the majority.
7. tests/compiler_cases.json: 40+ {text, expected} cases: every feature at least once, every operator, nested
   all/any/not, "it is not the case that ...", is_missing, empty lists, the number 1 vs true, the string "7000",
   enum plain words ("elderly customers", "aged 60 or more", "sent by RTGS"), outcome first vs last, freeze, stop vs
   continue, undefined features. tests/test_compiler.py: a unit test for the validator (offline) plus a marked
   live test (pytest -m live) that compiles all cases through the LLM and reports accuracy; compare `when` trees
   modulo order inside all/any.

ACCEPTANCE: the live compiler test is >= 95% exact; Night 0 replay = 100% with overrides DISABLED
(env NO_OVERRIDES=1); compiling a 6-rule ruleset takes < 6 s.

REPORT: 1. Files. 2. Accuracy on compiler_cases (list the failures). 3. Latency numbers. 4. Known weak spots.
```

✅ **Gate 7:** `NO_OVERRIDES=1` Night 0 replay passes 100%. Live compiler accuracy is ≥ 95%. Merge and redeploy, and set `ANTHROPIC_API_KEY` on the host.

---

## Step 8: PUKU, Part P4: Production deploy, hardening, load test

```
You are doing part P4 of "Night Watch": make the deployed service reliable for a 48-hour automated evaluation
(10 Dec 10 PM to 12 Dec 10 PM, Bangladesh time). The code is feature-complete.

READ FIRST: docs/NIGHT_WATCH_PLAN.md §1, §11, docs/Night_Watch_Problem_Statement.pdf §5, §6.2, §12.

YOU OWN: app/main.py (hardening only), deployment config files, tools/loadtest.py, docs/DEPLOY.md.

TASKS
1. main.py hardening: structured logging of every request (session_id, seq, type, status, decision, latency ms) to
   stdout, never logging secrets. Global exception handler: log the traceback; for a non-money event type return
   200 ack_body(); otherwise 500. Make sure /health never touches session state.
2. Deploy: one worker, always-on (no sleep), restart policy only on crash, at least 512 MB RAM, region close to
   the grader if known. Set ANTHROPIC_API_KEY and COMPILER_MODEL as secrets. HTTPS URL. Confirm cold start <
   90 s.
3. Uptime monitor (UptimeRobot or BetterStack) pinging /health every 1-5 min, with email alerts.
4. tools/loadtest.py: run 5 sessions at once, each with a rush of 30 concurrent money events plus out-of-order
   waves, against the PUBLIC URL; report p50/p95/max latency and any non-200/400/409 responses. Target: max < 3 s.
5. Run tools/replay.py for Night 0 and every tests/nights/*.json against the PUBLIC URL (with a session suffix).
6. docs/DEPLOY.md: host, URL, how to redeploy, how to view logs, env vars, the monitor link.

DO NOT change business logic files (session/pipeline/facts/features/rules).

REPORT: 1. Public URL. 2. Load-test numbers. 3. Replay results against the public URL. 4. Anything that worried you.
```

✅ **Gate 8:** the public URL passes the Night 0 replay, the load test max latency is < 3 s, and the monitor is active.

---

## Step 9: CLAUDE, Part C5: Integration review and bug fixing

```
You are doing the final technical pass on "Night Watch" (part C5). All parts are merged and deployed.

READ FIRST: docs/CONTRACTS.md, docs/NIGHT_WATCH_PLAN.md, both PDFs (re-read Problem Statement §6-§11 and Rule
Language §1.4-§1.8 carefully), tests/NIGHTS_README.md (the bug list from part P3), and the P4 load-test report:
<PASTE THE BUG LIST AND LOAD-TEST OUTPUT HERE>

TASKS
1. Run pytest -q, the Night 0 replay (also with NO_OVERRIDES=1, --dup and --shuffle-window 3), and every
   tests/nights/*.json. For each failure decide, citing the spec, whether the CODE or the TEST expectation is wrong,
   and fix whichever is wrong.
2. Review against the spec, line by line: the pipeline step order; HOLD capacity per Dhaka hour of the event ts;
   that facts are computed before any state change and before the history append; that facts include every fact of
   every enabled rule, never event.*; duplicate responses are byte-for-byte the stored ones; STALE_SEQ vs
   PAYLOAD_MISMATCH precedence; a 400 never stores state or takes a turn; verdict edge cases; INTERNAL credits;
   that a freeze is permanent; balance_after on every money response; the 8 s budget (gap wait + compile).
3. Check for concurrency bugs: shared mutable state across sessions, awaits inside the critical section that could
   reorder events, and futures never resolved (requests hanging).
4. Add a regression test for every bug you fix.
5. Do not refactor working code for style. Keep changes small and safe; the deadline is 10:00 PM.

REPORT: 1. Bugs found and fixed (file:line, why, the spec section). 2. Final test and replay results. 3. Remaining
risks ranked by marks at stake.
```

✅ **Gate 9:** everything is green. Merge, redeploy, rerun the replay against the public URL.

---

## Step 10: PUKU, Part P5: README, video script, submission

```
You are doing part P5 of "Night Watch": the final documentation and submission package. The deadline is 10:00 PM
(Bangladesh time) today; nothing may be committed after that.

READ: the whole repo, docs/NIGHT_WATCH_PLAN.md, docs/DEPLOY.md, tests/NIGHTS_README.md.

TASKS
1. README.md: what the service does; the architecture diagram (ASCII is fine): main → validation →
   SessionManager (ordering/dedupe) → pipeline (ledger, steps 1-7) → evaluator ← facts/features ← history;
   compiler (LLM + validator + cache + overrides); how to run locally, test, replay and deploy; the public URL;
   design decisions (single process + per-session locks, data-driven features, strict validation, never 422).
2. docs/VIDEO_SCRIPT.md: a 3-5 minute explanation video script with timestamps: problem → architecture → a live
   demo (curl /health, replay Night 0 showing 100%) → how the English rules are compiled (show one rule text and
   its JSON) → ordering/concurrency design → testing → closing.
3. A final checklist: the public URL works, the repo is public or shared with the organizers, no secrets in git
   (scan for keys), the monitor is on, the last commit is pushed before 10:00 PM.
4. Fill in the submission-form answers (base URL, GitHub URL, video link) in docs/SUBMISSION.md.

REPORT: 1. Files. 2. The checklist with ✅/❌. 3. The exact text to paste into the submission form.
```

✅ **Gate 10:** record the video, submit the form **before 10:00 PM**, and keep the service up until **12 Dec 10:00 PM**.

---

## Fix prompt (use whenever a gate fails)

For **Claude** (technical bugs) or **Puku** (its own parts):
```
The gate for step <N> failed. Here is the exact command and output:
<PASTE COMMAND + OUTPUT>
Expected per the spec: <WHAT SHOULD HAPPEN, cite the PDF section if you know it>.
Find the root cause (do not just special-case the test), fix it only in files your part owns
(see docs/CONTRACTS.md §1), add a regression test, rerun the gate, and report: cause, fix, gate result.
```

## If you fall behind, keep this priority order
1. The service is up and returns valid JSON for everything (Steps 1–2).
2. Ordering, duplicates and ledger (Steps 3–4), which make up ~50 marks.
3. Features (Step 5), 18 marks.
4. The compiler (Step 7). Without it, every rule except the Night 0 overrides never matches. That's still valid
   output, but you lose most rule and fact marks on the hidden nights.
5. Polish (Steps 8–10). Still, **submit the form no matter what** by 10:00 PM.
