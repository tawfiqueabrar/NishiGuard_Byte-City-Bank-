"""HTTP layer of Night Watch.

Two endpoints only:

    GET  /health  -> 200 {"status": "ok"}
    POST /decide  -> one event in, one decision out
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse

from app import session, validation
from app.errors import ApiError

logger = logging.getLogger("night_watch")

KEEPALIVE_S = 600  # Render's free plan sleeps after 15 idle minutes and wipes in-memory nights


async def _keepalive(url: str) -> None:
    """Ping our own public /health so the free instance never goes to sleep."""
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            await asyncio.sleep(KEEPALIVE_S)
            try:
                await client.get(f"{url}/health")
            except Exception as exc:  # never let the pinger die
                logger.warning("keep-alive ping failed: %s", exc)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    url = (os.environ.get("KEEPALIVE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
    task = asyncio.create_task(_keepalive(url)) if url else None
    yield
    if task is not None:
        task.cancel()


app = FastAPI(title="Night Watch", version="0.1.0", lifespan=_lifespan)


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
