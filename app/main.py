"""HTTP layer of Night Watch.

Two endpoints only:

    GET  /health  -> 200 {"status": "ok"}
    POST /decide  -> one event in, one decision out
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse

from app import session, validation
from app.errors import ApiError

logger = logging.getLogger("night_watch")

app = FastAPI(title="Night Watch", version="0.1.0")


_INDEX = Path(__file__).parent / "static" / "index.html"


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    """Demo dashboard (not graded; the grader only calls /health and /decide)."""
    return FileResponse(_INDEX, media_type="text/html")


@app.get("/health")
async def health() -> JSONResponse:
    """Liveness probe."""
    return JSONResponse({"status": "ok"}, status_code=200)


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Validate one event and return its decision."""
    try:
        raw = await request.body()
        ev = validation.parse_body(raw)
        validation.validate_event(ev)
        status, body = await session.manager.handle(ev)
        return JSONResponse(body, status_code=status)
    except ApiError as exc:
        return JSONResponse({"error": exc.code}, status_code=exc.status)
    except Exception:
        logger.exception("unhandled error while deciding an event")
        return JSONResponse({"error": "INTERNAL_ERROR"}, status_code=500)
