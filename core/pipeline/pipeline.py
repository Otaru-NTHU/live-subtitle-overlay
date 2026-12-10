"""Segment state machine: ASR events -> segments (partial -> final) -> MT fan-out.

Vendor-neutral: only talks to the ASREngine / MTEngine Protocols.

Rules (SPEC §3):
- every change to a segment bumps ``rev`` and is emitted;
- partial translations are throttled (``partial_tr_interval_ms``) or off;
- a partial translation that lands after the segment started finalizing is dropped;
- final translations use the previous ``context_sentences`` finals as context;
- the segment's ``final`` rev is emitted once all target languages are translated
  (a failing language keeps its last partial text and is reported as an engine event).
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.engines.base import ASREngine, EngineError, MTEngine
from core.models import ASREvent, Glossary, Segment

SegmentCallback = Callable[[Segment], Awaitable[None] | None]
EventCallback = Callable[[str, str, str], Awaitable[None] | None]  # kind, engine, detail
LatencyCallback = Callable[[int, float], Awaitable[None] | None]  # seg id, ms


@dataclass
class PipelineSettings:
    partial_translate: str = "throttled"  # "off" | "throttled"
    partial_tr_interval_ms: int = 700
    context_sentences: int = 2

    @classmethod
    def from_config(cls, cfg: dict, preset: dict | None = None) -> "PipelineSettings":
        """``"auto"`` values come from the hardware preset, then the built-in defaults."""
        preset = preset or {}
        base = cls()

        def pick(key: str):
            value = cfg.get(key, "auto")
            if value == "auto":
                return preset.get(key, getattr(base, key))
            return value

        return cls(
            partial_translate=pick("partial_translate"),
            partial_tr_interval_ms=int(pick("partial_tr_interval_ms")),
            context_sentences=int(pick("context_sentences")),
        )


async def _call(cb, *args) -> None:
    if cb is None:
        return
    result = cb(*args)
    if asyncio.iscoroutine(result):
        await result


class Pipeline:
    def __init__(
        self,
        asr: ASREngine,
        mt: MTEngine,
        *,
        source_lang: str,
        target_langs: list[str],
        settings: PipelineSettings | None = None,
        glossary: Glossary | None = None,
        on_segment: SegmentCallback | None = None,
        on_event: EventCallback | None = None,
        on_latency: LatencyCallback | None = None,
        clock: Callable[[], float] = time.monotonic,
        start_id: int = 1,
    ):
        self.asr = asr
        self.mt = mt
        self.source_lang = source_lang
        self.target_langs = list(dict.fromkeys(target_langs))
        self.settings = settings or PipelineSettings()
        self.glossary = glossary or Glossary()
        self.on_segment = on_segment
        self.on_event = on_event
        self.on_latency = on_latency
        self.clock = clock
        self.paused = False

        self._next_id = start_id
        self._open: Segment | None = None
        self._finalizing: set[int] = set()
        self._last_partial_tr: dict[int, float] = {}
        self._partial_inflight: set[int] = set()
        self._context: deque[str] = deque(maxlen=max(self.settings.context_sentences, 0) or 1)
        self._tasks: set[asyncio.Task] = set()
        self._runner: asyncio.Task | None = None

    # ------------------------------------------------------------ control --

    async def start(self) -> None:
        await self.asr.start(self.source_lang, self.glossary.hints())
        self._runner = asyncio.create_task(self._consume(), name="pipeline-consume")

    async def stop(self) -> None:
        await self.asr.stop()
        if self._runner:
            await self._runner
        await self.drain()
        for engine in (self.asr, self.mt):
            if close := getattr(engine, "aclose", None):
                await close()

    @property
    def next_id(self) -> int:
        return self._next_id

    async def drain(self) -> None:
        """Wait for in-flight translations (used by tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def set_targets(self, langs: list[str]) -> None:
        self.target_langs = list(dict.fromkeys(langs))

    async def feed(self, pcm16: bytes) -> None:
        if self.paused:
            return
        await self.asr.feed(pcm16)

    # ------------------------------------------------------------- events --

    async def _consume(self) -> None:
        try:
            async for event in self.asr.events():
                await self.handle(event)
        except EngineError as exc:
            await _call(self.on_event, "asr_error", exc.engine, str(exc))

    async def handle(self, event: ASREvent) -> None:
        if event.kind == "error":
            await _call(self.on_event, "asr_error", self.asr.name, event.text)
            return
        seg = self._open
        if seg is None:
            seg = Segment(id=self._next_id, engine=self._engine_label(), t_start=event.t_start)
            self._next_id += 1
            self._open = seg
        seg.src_text = event.text
        seg.t_end = event.t_end
        if self.source_lang in self.target_langs:
            seg.tr[self.source_lang] = event.text
        seg.tr.update(event.tr)

        if event.kind == "partial":
            seg.rev += 1
            await self._emit(seg)
            self._maybe_partial_translate(seg)
        else:
            self._open = None
            self._finalizing.add(seg.id)
            context = list(self._context)[-self.settings.context_sentences :] if self.settings.context_sentences else []
            if event.text.strip():
                self._context.append(event.text)
            self._spawn(self._finalize(seg, dict(event.tr), context, self.clock()))

    def _engine_label(self) -> str:
        return f"{self.asr.name}+{self.mt.name}"

    # -------------------------------------------------------- translation --

    def _langs_to_translate(self, already: dict[str, str]) -> list[str]:
        return [lang for lang in self.target_langs if lang != self.source_lang and lang not in already]

    def _maybe_partial_translate(self, seg: Segment) -> None:
        if self.settings.partial_translate != "throttled" or seg.id in self._partial_inflight:
            return
        now = self.clock()
        last = self._last_partial_tr.get(seg.id)
        if last is not None and (now - last) * 1000 < self.settings.partial_tr_interval_ms:
            return
        langs = self._langs_to_translate({})
        if not langs:
            return
        self._last_partial_tr[seg.id] = now
        self._partial_inflight.add(seg.id)
        self._spawn(self._partial_translate(seg, seg.src_text, langs))

    async def _partial_translate(self, seg: Segment, text: str, langs: list[str]) -> None:
        try:
            results = await self._translate_many(text, langs, list(self._context))
        finally:
            self._partial_inflight.discard(seg.id)
        if seg.id in self._finalizing or seg.status == "final" or not results:
            return  # stale: the final translation owns this segment now
        seg.tr.update(results)
        seg.rev += 1
        await self._emit(seg)

    async def _finalize(self, seg: Segment, e2e_tr: dict[str, str], context: list[str], t0: float) -> None:
        results = await self._translate_many(seg.src_text, self._langs_to_translate(e2e_tr), context)
        seg.tr.update(results)
        seg.status = "final"
        seg.rev += 1
        self._finalizing.discard(seg.id)
        self._last_partial_tr.pop(seg.id, None)
        await self._emit(seg)
        await _call(self.on_latency, seg.id, (self.clock() - t0) * 1000)

    async def _translate_many(self, text: str, langs: list[str], context: list[str]) -> dict[str, str]:
        if not text.strip() or not langs:
            return {}

        async def one(lang: str) -> tuple[str, str | None]:
            try:
                return lang, await self.mt.translate(text, self.source_lang, lang, context, self.glossary)
            except EngineError as exc:
                await _call(self.on_event, "mt_error", exc.engine, f"{lang}: {exc}")
                return lang, None

        pairs = await asyncio.gather(*(one(lang) for lang in langs))
        return {lang: out for lang, out in pairs if out}

    # -------------------------------------------------------------- utils --

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _emit(self, seg: Segment) -> None:
        await _call(self.on_segment, seg.model_copy(deep=True))
