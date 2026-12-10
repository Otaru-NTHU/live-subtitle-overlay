"""Audio sources yielding 16 kHz mono int16 PCM chunks.

- ``SilenceSource``: real-time silence, drives MockASR when no file is given.
- ``FileSource``: a WAV file played as if it were the microphone (``--audio-file``),
  so the full pipeline runs on machines without a microphone.
Microphone capture (sounddevice) arrives with the offline engines.
"""

from __future__ import annotations

import asyncio
import time
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol

import numpy as np

SAMPLE_RATE = 16000


class AudioSource(Protocol):
    def chunks(self) -> AsyncIterator[bytes]: ...


async def _paced(chunks: list[bytes] | None, chunk_s: float, generator=None) -> AsyncIterator[bytes]:
    """Yield chunks at wall-clock pace without drifting."""
    start = time.monotonic()
    i = 0
    while True:
        chunk = chunks[i] if chunks is not None else generator()
        if chunk is None:
            return
        yield chunk
        i += 1
        if chunks is not None and i >= len(chunks):
            return
        delay = start + i * chunk_s - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)


class SilenceSource:
    def __init__(self, chunk_ms: int = 100):
        self.chunk_s = chunk_ms / 1000
        self._chunk = bytes(int(SAMPLE_RATE * self.chunk_s) * 2)

    def chunks(self) -> AsyncIterator[bytes]:
        return _paced(None, self.chunk_s, lambda: self._chunk)


def load_wav_16k_mono(path: Path) -> np.ndarray:
    """Read a PCM WAV and convert it to 16 kHz mono int16."""
    with wave.open(str(path), "rb") as w:
        channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"unsupported WAV sample width: {width}")
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        n_out = int(round(len(data) * SAMPLE_RATE / rate))
        data = np.interp(np.linspace(0, len(data) - 1, n_out), np.arange(len(data)), data)
    return (np.clip(data, -1.0, 1.0) * 32767).astype("<i2")


class FileSource:
    def __init__(self, path: Path, chunk_ms: int = 100, realtime: bool = True, tail_silence_s: float = 1.5):
        self.chunk_s = chunk_ms / 1000
        self.realtime = realtime
        pcm = load_wav_16k_mono(Path(path))
        # Trailing silence lets the last sentence reach "final".
        pcm = np.concatenate([pcm, np.zeros(int(SAMPLE_RATE * tail_silence_s), dtype="<i2")])
        n = int(SAMPLE_RATE * self.chunk_s)
        self._chunks = [pcm[i : i + n].tobytes() for i in range(0, len(pcm), n)]

    async def _fast(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk
            await asyncio.sleep(0)

    def chunks(self) -> AsyncIterator[bytes]:
        if self.realtime:
            return _paced(self._chunks, self.chunk_s)
        return self._fast()
