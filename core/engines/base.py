"""Engine adapter interfaces.

Vendor-specific code lives only in adapters under ``asr/``, ``mt/``, ``e2e/``
(plus ``mock.py``). The pipeline talks to these Protocols and nothing else.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from core.models import ASREvent, Glossary


class EngineError(Exception):
    """Uniform failure raised by every adapter (timeouts, auth, network, model load).

    ``retryable`` hints whether the pipeline may retry or should fall back.
    """

    def __init__(self, engine: str, message: str, *, retryable: bool = False):
        super().__init__(f"[{engine}] {message}")
        self.engine = engine
        self.retryable = retryable


@runtime_checkable
class ASREngine(Protocol):
    name: str

    async def start(self, source_lang: str, hints: list[str]) -> None: ...

    async def feed(self, pcm16: bytes) -> None:
        """Feed 16 kHz mono signed 16-bit little-endian PCM."""
        ...

    def events(self) -> AsyncIterator[ASREvent]: ...

    async def stop(self) -> None: ...


@runtime_checkable
class MTEngine(Protocol):
    name: str

    async def translate(
        self, text: str, src: str, tgt: str, context: list[str], glossary: Glossary
    ) -> str: ...


@runtime_checkable
class E2EEngine(ASREngine, Protocol):
    """Streams recognition and translation together.

    ``start`` receives the target languages; emitted ``ASREvent.tr`` carries the
    languages the service translated. Languages listed by ``supported_targets``
    that are missing are fanned out to an MT engine by the pipeline.
    """

    def supported_targets(self, requested: list[str]) -> list[str]: ...

    async def set_targets(self, targets: list[str]) -> None: ...
