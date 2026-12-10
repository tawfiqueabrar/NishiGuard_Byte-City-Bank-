# NishiGuard — Byte City Bank

Night Watch hackathon project. Problem statement, plan and contracts are in `docs/`.

A real-time bank fraud rule engine: Python 3.12 + FastAPI, in-memory state, one worker.

## Live service

**Base URL:** https://nishiguard-byte-city-bank.onrender.com
_(pending until the first deploy)_

```bash
curl https://nishiguard-byte-city-bank.onrender.com/health
# {"status":"ok"}
```

`POST /decide` takes one banking event as JSON and returns one decision.

## Deploy on Render

The service is described by [`render.yaml`](render.yaml) (a Render Blueprint),
so the whole deployment is one click in the dashboard:

1. **Render -> New -> Blueprint**, then connect/select this GitHub repo
   (`tawfiqueabrar/NishiGuard_Byte-City-Bank-`).
2. Render reads `render.yaml` and shows one service, `nishiguard-byte-city-bank`
   (Free plan, Singapore, branch `main`).
3. Leave `ANTHROPIC_API_KEY` empty for now — it is only needed from Step 7, when
   the rule compiler starts calling the API.
4. **Apply.** Render builds and deploys; watch it under **Logs -> Build & Deploy**.

The start command runs a single worker (`--workers 1`) because the bank's state
lives in memory: a second worker would split it.

### Keep-alive (important)

Render's **Free** plan spins the instance down after ~15 minutes without
incoming traffic. A restart mid-night would wipe the in-memory state and blow
past the 8-second timeout, so keep a free **UptimeRobot** HTTP(s) monitor
pointing at `https://nishiguard-byte-city-bank.onrender.com/health` every
**5 minutes**. That is enough traffic to hold the instance awake.

## Run it locally

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

## Layout

| Path | What it is |
|---|---|
| `app/main.py` | HTTP layer: `GET /health`, `POST /decide` |
| `app/validation.py` | The 400-level checks (stateless) |
| `app/session.py` | Ordering, dedupe, reorder buffer, per-session locks |
| `app/pipeline.py` | Ledger and decision pipeline |
| `app/facts.py`, `app/rules/` | Fact engine, keyword table, compiler, evaluator |
| `tools/replay.py` | Replays a night file against a running server and diffs it |
| `render.yaml` | Render Blueprint: the deployment definition |
| `docs/` | Problem statement, plan, contracts, the Rule Language PDF, Night 0 |

## Tests

```bash
pytest -q
```

## Replay a night against a running server

```bash
python tools/replay.py docs/Night_Watch_Night_0.json --base http://localhost:8000
```

Options: `--session-suffix=-t1` (replay the same night again under a new session),
`--dup` (send every event twice and check the answer is identical), and
`--shuffle-window N` (reorder the events within windows of N).
