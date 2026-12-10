"""Streaming wrapper for batch recognizers (Whisper-style), SPEC §2.3.

- VAD cuts speech regions (with a short pre-roll).
- While a region is open, the whole region is re-decoded every
  ``partial_interval_s`` to produce partials. LocalAgreement: the common prefix
  of two consecutive hypotheses is "committed" and never shrinks on screen.
- Silence >= ``final_silence_ms`` or region length >= ``max_segment_s`` -> final
  decode of the region.

Subclasses implement ``load()`` and ``transcribe()`` (blocking; run in a thread).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable

import numpy as np

from core.engines.base import EngineError
from core.models import ASREvent

log = logging.getLogger(__name__)
SR = 16000
CJK = ("zh", "ja", "ko")


def _units(text: str, cjk: bool) -> list[str]:
    return list(text) if cjk else text.split(" ")


def _join(units: list[str], cjk: bool) -> str:
    return "".join(units) if cjk else " ".join(units)


def common_prefix(a: str, b: str, cjk: bool) -> str:
    ua, ub = _units(a, cjk), _units(b, cjk)
    n = 0
    while n < min(len(ua), len(ub)) and ua[n] == ub[n]:
        n += 1
    # A trailing Latin word may still be growing ("transl" -> "translation").
    if not cjk and n and n == len(ua) != len(ub):
        n -= 1
    return _join(ua[:n], cjk)


class LocalAgreement:
    def __init__(self, cjk: bool):
        self.cjk = cjk
        self.prev = ""
        self.committed = ""

    def update(self, hyp: str) -> str:
        """Return the text to display: committed prefix + newest tail."""
        agreed = common_prefix(self.prev, hyp, self.cjk)
        if len(agreed) > len(self.committed) and agreed.startswith(self.committed):
            self.committed = agreed
        self.prev = hyp
        if hyp.startswith(self.committed):
            return hyp
        # The new hypothesis rewrote committed text: keep what was committed on screen.
        tail = hyp[len(common_prefix(self.committed, hyp, self.cjk)) :]
        sep = "" if self.cjk or not tail else " "
        return (self.committed + sep + tail.lstrip()).strip()

    def reset(self) -> None:
        self.prev = self.committed = ""


class VadChunkedASR:
    name = "streaming"

    def __init__(
        self,
        *,
        vad_threshold: float = 0.5,
        final_silence_ms: int = 500,
        max_segment_s: float = 12.0,
        partial_interval_s: float = 0.8,
        preroll_ms: int = 300,
        min_speech_ms: int = 200,
        vad: Callable[[np.ndarray], list[float]] | None = None,
        **_: object,
    ):
        self.vad_threshold = vad_threshold
        self.final_silence_s = final_silence_ms / 1000
        self.max_segment_s = max_segment_s
        self.partial_interval_s = partial_interval_s
        self.preroll = int(SR * preroll_ms / 1000)
        self.min_speech_s = min_speech_ms / 1000
        self._vad = vad
        self.source_lang = "zh-TW"
        self.hints: list[str] = []
        self._queue: asyncio.Queue[ASREvent | None] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._reset_stream()

    # ------------------------------------------------------- subclass API --

    def load(self) -> None:
        """Load models (blocking). Raise EngineError on failure."""

    def transcribe(self, audio: np.ndarray, prompt: str) -> str:
        raise NotImplementedError

    def make_prompt(self) -> str:
        return "、".join(self.hints) if self.hints else ""

    # ------------------------------------------------------- ASREngine API --

    async def start(self, source_lang: str, hints: list[str]) -> None:
        self.source_lang = source_lang
        self.hints = hints
        self._cjk = source_lang.split("-")[0] in CJK
        self._agree = LocalAgreement(self._cjk)
        if self._vad is None:
            from core.vad.silero import SileroVAD

            self._vad = SileroVAD()
        try:
            await asyncio.to_thread(self.load)
        except EngineError:
            raise
        except Exception as exc:  # model download / CUDA DLL problems
            raise EngineError(self.name, f"load failed: {exc}") from exc

    async def feed(self, pcm16: bytes) -> None:
        audio = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        probs = self._vad(audio)
        if probs:  # 100 ms chunks are fine-grained enough for a 500 ms silence rule
            self._speech_flag = max(probs) >= self.vad_threshold
        self._step(audio, self._speech_flag)
        self._samples += len(audio)

    async def events(self) -> AsyncIterator[ASREvent]:
        while True:
            event = await self._queue.get()
            if event is None:
                return
            yield event

    async def stop(self) -> None:
        if self._in_speech:
            self._finish()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        await self._queue.put(None)

    # ---------------------------------------------------------- internals --

    def _reset_stream(self) -> None:
        self._samples = 0
        self._speech_flag = False
        self._preroll_buf = np.zeros(0, dtype=np.float32)
        self._region: list[np.ndarray] = []
        self._region_len = 0
        self._region_start = 0.0
        self._in_speech = False
        self._silence_s = 0.0
        self._speech_s = 0.0
        self._last_partial_at = 0.0
        self._generation = 0

    def _now(self) -> float:
        return self._samples / SR

    def _step(self, chunk: np.ndarray, speech: bool) -> None:
        if not self._in_speech:
            if speech:
                self._in_speech = True
                self._generation += 1
                self._region = [self._preroll_buf, chunk]
                self._region_len = len(self._preroll_buf) + len(chunk)
                self._region_start = max(0.0, self._now() - len(self._preroll_buf) / SR)
                self._silence_s = 0.0
                self._speech_s = len(chunk) / SR
                self._last_partial_at = 0.0
                self._agree.reset()
            else:
                self._preroll_buf = np.concatenate([self._preroll_buf, chunk])[-self.preroll :]
            return

        self._region.append(chunk)
        self._region_len += len(chunk)
        dur = len(chunk) / SR
        if speech:
            self._silence_s = 0.0
            self._speech_s += dur
        else:
            self._silence_s += dur

        region_s = self._region_len / SR
        if self._silence_s >= self.final_silence_s or region_s >= self.max_segment_s:
            self._finish()
        elif (
            self._speech_s >= self.min_speech_s
            and region_s - self._last_partial_at >= self.partial_interval_s
            and not self._lock.locked()
        ):
            self._last_partial_at = region_s
            self._spawn(self._decode_partial(self._audio(), self._generation, self._region_start))

    def _audio(self) -> np.ndarray:
        return np.concatenate(self._region) if self._region else np.zeros(0, dtype=np.float32)

    def _finish(self) -> None:
        audio, start, gen = self._audio(), self._region_start, self._generation
        speech_s = self._speech_s
        cut_by_length = self._silence_s < self.final_silence_s
        self._in_speech = False
        self._generation += 1  # drops partial results still in flight
        self._region, self._region_len = [], 0
        self._preroll_buf = np.zeros(0, dtype=np.float32)
        if cut_by_length:
            # Long monologue: keep listening in a fresh region right away.
            self._in_speech = True
            self._generation += 1
            self._region_start = self._now()
            self._silence_s = 0.0
            self._speech_s = 0.0
            self._last_partial_at = 0.0
            self._agree.reset()
        if speech_s >= self.min_speech_s:
            self._spawn(self._decode_final(audio, gen, start))

    async def _run_decode(self, audio: np.ndarray) -> str:
        try:
            return (await asyncio.to_thread(self.transcribe, audio, self.make_prompt())).strip()
        except EngineError:
            raise
        except Exception as exc:
            raise EngineError(self.name, f"decode failed: {exc}") from exc

    async def _decode_partial(self, audio: np.ndarray, gen: int, start: float) -> None:
        async with self._lock:
            if gen != self._generation:
                return
            text = await self._run_decode(audio)
        if gen != self._generation or not text:
            return
        shown = self._agree.update(text)
        await self._queue.put(ASREvent("partial", shown, start, start + len(audio) / SR))

    async def _decode_final(self, audio: np.ndarray, gen: int, start: float) -> None:
        async with self._lock:
            text = await self._run_decode(audio)
        if text:
            await self._queue.put(ASREvent("final", text, start, start + len(audio) / SR))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)

        def done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and (exc := t.exception()):
                log.error("ASR decode error: %s", exc)
                self._queue.put_nowait(ASREvent("error", str(exc), self._now(), self._now()))

        task.add_done_callback(done)
