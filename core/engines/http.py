"""HTTP helper for adapters: per-request timeout, bounded retries, uniform EngineError."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from core.engines.base import EngineError

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


async def post_json(
    client: httpx.AsyncClient,
    engine: str,
    url: str,
    *,
    json: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout_s: float,
    retries: int,
    backoff_s: float = 0.3,
) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = await client.post(url, json=json, headers=headers, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            last = EngineError(engine, f"timeout after {timeout_s}s", retryable=True)
            last.__cause__ = exc
        except httpx.HTTPError as exc:
            last = EngineError(engine, f"connection error: {exc.__class__.__name__}: {exc}", retryable=True)
        else:
            if r.status_code < 400:
                try:
                    return r.json()
                except ValueError as exc:
                    raise EngineError(engine, "invalid JSON response") from exc
            # Never echo request headers (they may hold keys); the body is the service's message.
            message = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code not in RETRYABLE_STATUS:
                raise EngineError(engine, message)
            last = EngineError(engine, message, retryable=True)
        if attempt < retries:
            await asyncio.sleep(backoff_s * (2**attempt))
    assert last is not None
    raise last
