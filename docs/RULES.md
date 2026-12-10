# NishiGuard_Byte-City-Bank: THE RULES (follow every one, every step)

Copy this file into the repo as `docs/RULES.md`. Paste the **RULES BLOCK** (section C) at the TOP of every prompt
you give to Puku or Claude.

---

## A. Work rules (how we build; these protect the project)

1. **One AI per folder at a time.** Never run Puku and Claude in the same folder simultaneously. For parallel work use
   `git worktree add "../ruet hacathon project-<part>" -b <branch> main`.
2. **One step at a time, in order:** P1 → P2 → C1 → C2 → C3 → P3 → C4 → P4 → C5 → P5.
   Don't start a step until the previous step's ✅ Gate has passed.
3. **Every step gets its own branch** (`part-c3-features`, ...) created from an up-to-date `main`.
4. **Commit only your own files, by name.** `git add <files>`, never `git add .` / `git add -A`.
5. **Gate, then commit, then merge, then push** at the end of every step:
   `pytest -q` passes → Night 0 replay result as expected → `git checkout main && git pull && git merge <branch> && git push`.
6. **Never change an interface in `docs/CONTRACTS.md`.** Adding is fine; renaming or removing is not.
7. **Never commit secrets.** API keys only in `.env` (git-ignored) and in Render → Environment.
8. **New chat per step** for Puku and Claude (long chats lose context and make mistakes).
9. **Every problem goes in `PROBLEM_LOG.md`** (paste exact output), then ask Claude.
10. **After 10:00 PM (10 Dec): no pushes to `main`.** Render redeploys on push, which wipes the in-memory state.
    Keep the service up until **12 Dec 10:00 PM** (and until the final on 1-2 Jan).
11. **Submit the form before 10:00 PM** whatever state the project is in (URL + repo + video).

## B. Correctness rules (what the grader checks; break one and you lose marks)

**Exactness**
1. Apply the rules **exactly as written**, even when they look wrong. Never add your own fraud checks.
2. One correct answer per event. Enum strings exact (UPPER_CASE). `explanation` is required on money events but not scored.

**HTTP**
3. `/health` → 200 `{"status":"ok"}`. Every answer is JSON within **8 s** (including waiting and rule compiling).
4. Errors: 400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT;
   409 PAYLOAD_MISMATCH / STALE_SEQ. A 400 event changes nothing, is not stored, and does not use up its seq.
5. Never answer 422 in practice: always ACK rules events (a 422 is never the expected answer).

**Ordering & idempotency**
6. Process strictly in `seq` order per session. Wait for a missing seq at most `gap_timeout_ms` (1500 ms), then
   give it up. A later copy gets 409 STALE_SEQ.
7. A duplicate (same seq, same payload) gets **exactly the first answer**, even after the rules change. Different payload → 409.
8. Sessions never share state. Several nights run at once. One lock per session, never a global lock.

**Ledger**
9. Pipeline order: money-in → frozen → funds → rules → hold capacity → freeze → apply & store.
10. APPROVE debits; HOLD reserves; DECLINE changes nothing; money-in is always credited (even if frozen).
11. Hold capacity is counted per **Dhaka clock hour of the event's ts**. Only final HOLDs count, and capacity never comes back.
12. FRAUD verdict on an open hold releases it; LEGIT captures it (and credits an INTERNAL receiver). Other cases: no money effect.
    A FRAUD verdict on a TRANSFER marks its payee as confirmed fraud.
13. A freeze is permanent for the night.

**Rules & facts**
14. Enabled rules only; sorted by priority, then id. A matching `stop` rule ends evaluation.
15. Missing / null / wrong type → the leaf is **false** for every op except is_missing (including neq, not_in).
    Booleans are not numbers. contains_any = NFC + lowercase.
16. `facts` = every non-`event.*` fact read by **any enabled rule** (even unmatched ones, even after a stop),
    `null` if missing. Computed **before** the event changes any state.
17. Features use the history of processed events only; window `[t−W, t]` inclusive; "minutes since" rounded down;
    "current event counts" only where the table says so; only the defined windows exist; anything undefined → missing.

## C. RULES BLOCK: paste at the top of EVERY prompt

```
PROJECT RULES (mandatory):
- Read docs/RULES.md, docs/CONTRACTS.md and docs/NIGHT_WATCH_PLAN.md before coding.
- Follow the spec EXACTLY (docs/*.pdf). Never add own fraud logic. When unsure, cite the spec section and ask.
- Do not change any interface in CONTRACTS.md (adding is fine; renaming/removing is not).
- Work only on the branch named in this prompt; edit only the files this step owns.
- Commit only your files by name (git add <files>), NEVER `git add .`. Never commit secrets or .env.
- Before finishing: run `pytest -q` and the Night 0 replay
  (`python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000 --session-suffix=-chk`)
  and paste both results.
- End with the REPORT the prompt asks for. Don't claim anything you didn't run.
```
