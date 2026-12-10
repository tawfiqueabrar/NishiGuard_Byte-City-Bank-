# Night Watch: Shared Contracts (the single source of truth for every part)

Every part (Puku or Claude) MUST code against exactly these file names, function signatures and data
shapes. If you think a contract is wrong, do not change it silently. Write the problem in your final
report instead. You may **add** helper functions or fields; you may **never rename or remove** anything
listed here.

Language: **Python 3.12**. Framework: **FastAPI + uvicorn**. Run with **one worker** (state is in memory).
Specs: `docs/NIGHT_WATCH_PLAN.md`, `docs/Night_Watch_Problem_Statement.pdf`, `docs/Night_Watch_Rule_Language.pdf`,
sample night `docs/Night_Watch_Night_0.json`.

---

## 1. Repository layout and ownership

```
night-watch/
  docs/                      # PDFs, Night 0 JSON, NIGHT_WATCH_PLAN.md, CONTRACTS.md, PROMPTS
  app/
    __init__.py
    main.py                  # Part 1 (Puku)    HTTP layer
    errors.py                # Part 1 (Puku)    ApiError
    constants.py             # Part 1 (Puku)    enums / event-type sets / ack_body()
    timeutil.py              # Part 1 (Puku)    timestamp helpers
    validation.py            # Part 1 (Puku)    400 checks
    state.py                 # Part 1 (Puku)    bank-state dataclasses
    session.py               # Part 2 (Claude)  ordering, dedupe, concurrency   (Part 1 writes a stub)
    pipeline.py              # Part 3 (Claude)  ledger + decision pipeline      (Part 1 writes a stub)
    facts.py                 # Part 4 (Claude)  get_fact()                      (Part 1 writes a stub)
    features.py              # Part 4 (Claude)  f.* feature engine
    rules/
      __init__.py
      types.py               # Part 1 (Puku)    CompiledRule / CompiledRuleset / RuleResult
      keywords.py            # Part 1 (Puku)    keyword catalogue transcribed from the PDF
      evaluator.py           # Part 3 (Claude)  condition evaluation + rule running
      compiler.py            # Part 5 (Claude)  English -> CompiledRuleset     (Part 1 writes a stub)
      overrides.py           # Part 1 (Puku)    hand-compiled rules for Night 0 (seed/cache)
      prompt.md              # Part 5 (Claude)  LLM system prompt
  tools/
    replay.py                # Part 1 (Puku)    replays a night file against a running server and diffs
  tests/
    nights/                  # Part 6 (Puku)    hand-written test nights (Night-0 format)
    test_*.py                # each part adds its own unit tests
  requirements.txt, Dockerfile, Procfile, README.md, .env.example, .gitignore
```

Git: one repo. Each part works on branch `part-N-<name>`, and it gets merged into `main` when its acceptance tests pass.
**Only edit the files your part owns.** If you must touch another part's file, keep the edit minimal and list it in your report.

---

## 2. `app/errors.py`
```python
class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code); self.status = status; self.code = code
```
`main.py` turns it into `JSONResponse(status_code=e.status, content={"error": e.code})`.

## 3. `app/constants.py`
```python
EVENT_TYPES: frozenset[str]   # the 15 types
MONEY_IN  = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY     = MONEY_IN | MONEY_OUT
RAILS = {"NPSB","BEFTN","RTGS","INTERNAL"}; ENTRY_MODES = {"ONLINE","POS"}; VERDICTS = {"FRAUD","LEGIT"}
SEGMENTS = {...6}; AGE_BANDS = {"18-25","26-35","36-45","46-59","60+"}
DECISIONS = {"APPROVE","HOLD","DECLINE"}
FRAUD_REASONS = {"ACCOUNT_TAKEOVER","MULE_ACTIVITY","SOCIAL_ENGINEERING_SCAM","CARD_TESTING","DORMANT_REACTIVATION"}
REASONS = FRAUD_REASONS | {"NONE"}
def ack_body() -> dict:   # fresh dict every call
    return {"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

## 4. `app/timeutil.py`
```python
def parse_ts(s: str) -> datetime        # strict "YYYY-MM-DDTHH:MM:SS+06:00", aware; raises ValueError
def parse_date(s: str) -> date          # strict "YYYY-MM-DD"; raises ValueError
def minutes_between(earlier: datetime, later: datetime) -> int   # floor of whole minutes
def dhaka_hour(dt: datetime) -> int     # 0..23 in UTC+6
def dhaka_date(dt: datetime) -> date
def hour_bucket(dt: datetime) -> str    # "YYYY-MM-DDTHH" in Dhaka time
```

## 5. `app/validation.py` (stateless 400 checks)
```python
def parse_body(raw: bytes) -> dict                  # ApiError(400,"MALFORMED_JSON") if not JSON or not an object
def validate_event(ev: dict) -> None                # ApiError 400 MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE
def validate_accounts(ev: dict, state) -> None      # ApiError 400 UNKNOWN_ACCOUNT (stateful; called by session.py)
```
Rules: booleans are NOT integers (`type(x) is int`). `memo` may be absent or null. `counterparty.first_seen` key must
exist but may be null (else a strict date). Unknown extra fields are ignored. Type-specific fields only apply to their type.

## 6. `app/state.py`
```python
@dataclass
class Account:
    account_id: str; customer_id: str; available: int; frozen: bool = False

@dataclass
class Hold:
    seq: int; account_id: str; amount: int
    rail: str | None = None; cp_account_id: str | None = None; is_open: bool = True

@dataclass
class HistEntry:              # one processed, valid, non-duplicate event
    seq: int; type: str; dt: datetime; event: dict   # event = the raw request dict (never mutated)

@dataclass
class SessionState:           # bank state of one night (ordering state lives in session.py)
    session_id: str
    config: dict
    accounts: dict[str, Account]
    ruleset: "CompiledRuleset"
    history: list[HistEntry] = field(default_factory=list)
    holds: dict[int, Hold] = field(default_factory=dict)              # by seq
    hold_count_by_hour: dict[str, int] = field(default_factory=dict)  # hour_bucket -> final HOLDs
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    money_decisions: dict[int, str] = field(default_factory=dict)      # seq -> final decision
```

## 7. `app/rules/types.py`
Condition = plain dict: `{"fact","op","value"}` | `{"all":[...]}` | `{"any":[...]}` | `{"not": cond}`.
Ops: `eq neq gt gte lt lte in not_in contains_any is_missing`.
```python
@dataclass
class CompiledRule:
    id: str; priority: int; enabled: bool; when: dict
    decision: str; reason: str; freeze: bool; stop: bool; text: str = ""

@dataclass
class CompiledRuleset:
    version: str; default_decision: str; default_reason: str
    rules: list[CompiledRule]          # ALL rules incl. disabled; evaluator sorts/filters
    ok: bool = True                    # False only if compilation totally failed

@dataclass
class RuleResult:
    decision: str; reason_codes: list[str]; matched_rules: list[str]
    freeze: bool                        # any matched DECLINE rule had freeze=True
```

## 8. `app/rules/keywords.py`
```python
@dataclass(frozen=True)
class Keyword:
    name: str          # e.g. "f.out_count_10m", "counterparty.is_new", "event.amount"
    kind: str          # "event" | "builtin" | "feature"
    type: str          # "int" | "bool" | "str" | "date" | "any"
    description: str   # verbatim meaning from the Rule Language PDF §2
KEYWORDS: dict[str, Keyword]   # every keyword, with {N} templates EXPANDED (f.out_count_10m, _15m, ...)
def is_known(name: str) -> bool
```

## 9. `app/facts.py` (Part 4)
```python
def get_fact(name: str, event: dict, state: SessionState) -> Any
```
Returns the value, or **None when missing** (missing, null, unknown keyword, or not applicable all give None).
Handles `event.<dotted.path>`, built-ins (`account.*`, `txn.*`, `counterparty.*`) and `f.*`.
**Must be called BEFORE the current event is appended to `state.history`, and BEFORE its money effect is applied.**

## 10. `app/rules/evaluator.py` (Part 3)
```python
def evaluate(cond: dict, get: Callable[[str], Any]) -> bool
def facts_read(ruleset: CompiledRuleset) -> list[str]   # non-"event." fact names of ENABLED rules, first-appearance order
def run_rules(ruleset: CompiledRuleset, get: Callable[[str], Any]) -> RuleResult
```

## 11. `app/rules/compiler.py` (Part 5; Part 1 writes a stub)
```python
async def compile_ruleset(ruleset_json: dict) -> CompiledRuleset   # never raises
def precompile(ruleset_json: dict) -> None                          # fire-and-forget warm-up (cache by text)
```
Stub behaviour (Part 1): rules whose text is in `overrides.OVERRIDES` use that compiled form; every other rule
compiles to `when={"any": []}` (never matches). Part 5 keeps the overrides lookup as a first-level cache.

## 12. `app/pipeline.py` (Part 3; Part 1 writes a stub)
```python
async def start_session(event: dict) -> tuple[SessionState, int, dict]   # SESSION_START -> (state, 200, ack)
async def process_event(state: SessionState, event: dict) -> tuple[int, dict]
```
Preconditions: event is valid, in its correct seq turn, new (not a duplicate), and accounts are validated.
`process_event` handles every non-start type, appends a `HistEntry` to `state.history` at the end, and returns
`(status, body)`.

## 13. `app/session.py` (Part 2; Part 1 writes a stub)
```python
class SessionManager:
    async def handle(self, event: dict) -> tuple[int, dict]
manager = SessionManager()       # module-level singleton used by main.py
```
Owns: UNKNOWN_SESSION, validate_accounts call, dedupe / PAYLOAD_MISMATCH, STALE_SEQ, reorder buffer + gap
timeout, per-session asyncio.Lock, storing responses per seq.

## 14. `app/main.py`
```
GET  /health -> 200 {"status":"ok"}
POST /decide -> raw = await request.body()
               ev = validation.parse_body(raw); validation.validate_event(ev)
               status, body = await session.manager.handle(ev)
               return JSONResponse(body, status_code=status)
ApiError -> {"error": code} with its status.  Any other exception -> log it, return 500 (to be hardened in Part 6).
```

## 15. Response body conventions
- Non-money events: `ack_body()`.
- Money events always carry `balance_after` (int) and `explanation` (str).
- `facts` is only on responses that reached the rule engine: `{name: get_fact(name) for name in facts_read(ruleset)}`.
- System-code responses (ACCOUNT_FROZEN / INSUFFICIENT_FUNDS) have `matched_rules: []`, `actions: []`, no facts.
