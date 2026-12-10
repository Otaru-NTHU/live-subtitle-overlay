"""WebSocket connection registry and broadcast."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter

from fastapi import WebSocket
from pydantic import BaseModel

log = logging.getLogger(__name__)

# Peer addresses allowed to use /ws/control and /ws/overlay. Starlette's TestClient
# reports "testclient"; a real socket always reports an IP, so it can't spoof it.
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def is_local(ws: WebSocket) -> bool:
    return ws.client is not None and ws.client.host in LOCAL_HOSTS


class Hub:
    def __init__(self) -> None:
        self.overlays: set[WebSocket] = set()
        self.controls: set[WebSocket] = set()
        self.audience: dict[WebSocket, str | None] = {}

    def audience_counts(self) -> dict[str, int]:
        return dict(Counter(lang for lang in self.audience.values() if lang))

    @staticmethod
    async def send(ws: WebSocket, msg: BaseModel) -> bool:
        try:
            await ws.send_text(msg.model_dump_json())
            return True
        except Exception:  # client went away mid-send
            return False

    async def _broadcast(self, targets: list[WebSocket], msg: BaseModel) -> None:
        if not targets:
            return
        payload = msg.model_dump_json()

        async def one(ws: WebSocket) -> None:
            try:
                await ws.send_text(payload)
            except Exception:
                self.drop(ws)

        await asyncio.gather(*(one(ws) for ws in targets))

    async def to_overlays(self, msg: BaseModel) -> None:
        await self._broadcast(list(self.overlays), msg)

    async def to_controls(self, msg: BaseModel) -> None:
        await self._broadcast(list(self.controls), msg)

    async def to_audience(self, lang: str, msg: BaseModel) -> None:
        await self._broadcast([ws for ws, l in self.audience.items() if l == lang], msg)

    def drop(self, ws: WebSocket) -> None:
        self.overlays.discard(ws)
        self.controls.discard(ws)
        self.audience.pop(ws, None)
