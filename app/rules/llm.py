"""LLM client for the rule compiler, configured ONLY by environment variables.

    LLM_PROVIDER   "openai_compatible" (default) | "anthropic"
    LLM_BASE_URL   e.g. https://host/v1           (openai_compatible)
    LLM_API_KEY    never logged
    LLM_MODEL      primary model name
    LLM_FALLBACK_MODEL    tried when the primary fails (timeout, 429, 5xx, bad JSON)
    LLM_REASONING_EFFORT  sent as "reasoning_effort" to the PRIMARY model only
                          (some fallback models reject it with HTTP 400)
    LLM_TIMEOUT_S  per-call timeout in seconds (default 5)

A local `.env` is loaded if present. `complete_json()` returns the first JSON
object of the model's reply, or raises LLMError.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import httpx

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - optional in tests
    pass

logger = logging.getLogger("night_watch.llm")


class LLMError(Exception):
    """The LLM could not give a usable JSON object."""


def configured() -> bool:
    return bool(os.environ.get("LLM_API_KEY"))


def _timeout() -> float:
    try:
        return float(os.environ.get("LLM_TIMEOUT_S", "5"))
    except ValueError:
        return 5.0


def extract_json(text: str) -> dict:
    """The first complete JSON object in `text` (tolerates code fences and prose)."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            obj, _ = decoder.raw_decode(text, start)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        start = text.find("{", start + 1)
    raise LLMError("no JSON object in the reply")


async def complete_json(system: str, user: str, timeout: float | None = None) -> dict:
    """One completion; returns the parsed JSON object.

    The primary model (LLM_MODEL) is tried first; on any failure (timeout, 429,
    5xx, unusable reply) the same request goes to LLM_FALLBACK_MODEL if set.
    """
    if not configured():
        raise LLMError("LLM_API_KEY is not set")
    provider = os.environ.get("LLM_PROVIDER", "openai_compatible").strip().lower()
    if provider == "anthropic":
        return await _anthropic(system, user)

    primary = os.environ.get("LLM_MODEL", "")
    fallback = os.environ.get("LLM_FALLBACK_MODEL", "")
    effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
    t = timeout if timeout is not None else _timeout()
    try:
        return await _openai_compatible(system, user, primary, {"reasoning_effort": effort} if effort else {}, t)
    except LLMError as exc:
        if not fallback or fallback == primary:
            raise
        logger.warning("primary model failed (%s); trying the fallback model", exc)
        return await _openai_compatible(system, user, fallback, {}, t)


# ----------------------------------------------------------------------------
# OpenAI-compatible /chat/completions
# ----------------------------------------------------------------------------

_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=_timeout())
    return _client


async def _openai_compatible(system: str, user: str, model: str, extra: dict, timeout: float) -> dict:
    base = os.environ.get("LLM_BASE_URL", "").rstrip("/")
    if not base:
        raise LLMError("LLM_BASE_URL is not set")
    headers = {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"}
    body: dict[str, Any] = {
        "model": model,
        "temperature": 0,
        **extra,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
    }
    url = f"{base}/chat/completions"
    try:
        resp = await _http().post(url, json=body, headers=headers, timeout=timeout)
        if 400 <= resp.status_code < 500 and resp.status_code not in (401, 403, 429):
            # some servers reject response_format: retry once without it
            body.pop("response_format")
            resp = await _http().post(url, json=body, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            raise LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        content = resp.json()["choices"][0]["message"]["content"]
    except httpx.TimeoutException as exc:
        raise LLMError("timeout") from exc
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMError(f"bad response: {type(exc).__name__}") from exc
    if not isinstance(content, str):
        raise LLMError("reply has no text")
    return extract_json(content)


# ----------------------------------------------------------------------------
# Anthropic (optional)
# ----------------------------------------------------------------------------

async def _anthropic(system: str, user: str) -> dict:
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover
        raise LLMError("anthropic SDK not installed") from exc
    client = anthropic.AsyncAnthropic(api_key=os.environ["LLM_API_KEY"], timeout=_timeout(), max_retries=0)
    try:
        # Current Claude models reject non-default temperature and forced tool
        # choice, so ask for JSON in the prompt and parse it from the text.
        msg = await client.messages.create(
            model=os.environ.get("LLM_MODEL") or "claude-sonnet-5-5",
            max_tokens=4000,
            system=system,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.APITimeoutError as exc:
        raise LLMError("timeout") from exc
    except anthropic.APIError as exc:
        raise LLMError(f"anthropic error: {type(exc).__name__}") from exc
    if msg.stop_reason == "refusal":
        raise LLMError("refused")
    text = "".join(b.text for b in msg.content if b.type == "text")
    return extract_json(text)
