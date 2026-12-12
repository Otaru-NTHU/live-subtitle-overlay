"""Microphone capture with sounddevice, resampled to 16 kHz mono int16.

Devices are captured at their native rate (WASAPI shared mode rejects others)
and resampled here.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncIterator

import numpy as np

from core.engines.base import EngineError

log = logging.getLogger(__name__)
SAMPLE_RATE = 16000
# macOS hands out digital silence (exact zeros) instead of an error when the app
# that launched us has no microphone permission. Real microphones never do that.
MAC_SILENT_S = 2.0
MAC_PERMISSION_HINT = (
    "沒有收到任何聲音：macOS 可能沒有允許麥克風權限。請到「系統設定 › 隱私權與安全性 › 麥克風」"
    "允許啟動本程式的 App（從終端機啟動時是「終端機」），然後重新啟動本程式。"
)


def _preferred_hostapi(sd) -> int | None:
    """Pick one host API so each microphone is listed once (Windows lists MME/DS/WASAPI copies)."""
    apis = sd.query_hostapis()
    # MME on Windows: every device shows up and any rate works (WASAPI can enumerate
    # devices with no name/channels and rejects non-native rates).
    order = ["MME", "Windows WASAPI"] if sys.platform == "win32" else ["Core Audio", "ALSA"]
    for wanted in order:
        for i, api in enumerate(apis):
            if api["name"] == wanted:
                return i
    return None


def list_input_devices() -> list[dict]:
    try:
        import sounddevice as sd
    except Exception as exc:  # PortAudio missing
        log.warning("sounddevice unavailable: %s", exc)
        return []
    api = _preferred_hostapi(sd)
    default_in = sd.query_hostapis(api)["default_input_device"] if api is not None else sd.default.device[0]
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] < 1 or (api is not None and d["hostapi"] != api):
            continue
        if sys.platform == "win32" and ("Sound Mapper" in d["name"] or "音效對應表" in d["name"]):
            continue  # MME's alias for "default"
        out.append({"name": d["name"], "default": i == default_in})
    return out


def _find_device(sd, name: str | None) -> int | None:
    if not name:
        return None  # system default
    api = _preferred_hostapi(sd)
    for i, d in enumerate(sd.query_devices()):
        if d["name"] == name and d["max_input_channels"] > 0 and (api is None or d["hostapi"] == api):
            return i
    raise EngineError("audio", f"microphone not found: {name}")


def resample(x: np.ndarray, rate: int) -> np.ndarray:
    if rate == SAMPLE_RATE or len(x) == 0:
        return x
    n_out = int(round(len(x) * SAMPLE_RATE / rate))
    return np.interp(np.linspace(0, len(x) - 1, n_out), np.arange(len(x)), x).astype(np.float32)


class MicSource:
    def __init__(self, device: str | None = None, chunk_ms: int = 100):
        self.device = device
        self.chunk_ms = chunk_ms
        self.issue = ""  # non-fatal problem to show in the control panel (e.g. macOS permission)

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            import sounddevice as sd
        except Exception as exc:
            raise EngineError("audio", f"sounddevice unavailable: {exc}") from exc
        index = _find_device(sd, self.device)
        if index is None:
            api = _preferred_hostapi(sd)
            index = sd.query_hostapis(api)["default_input_device"] if api is not None else None
        info = sd.query_devices(index, "input") if index is not None else sd.query_devices(kind="input")
        rate = int(info["default_samplerate"])
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=100)

        def callback(indata, frames, time_info, status):  # PortAudio thread
            if status:
                log.debug("mic status: %s", status)
            data = indata[:, 0].copy()

            def put() -> None:
                if queue.full():  # consumer stalled: drop oldest rather than grow latency
                    queue.get_nowait()
                queue.put_nowait(data)

            loop.call_soon_threadsafe(put)

        try:
            stream = sd.InputStream(
                device=index, channels=1, samplerate=rate, dtype="float32",
                blocksize=int(rate * self.chunk_ms / 1000), callback=callback,
            )  # fmt: skip
        except Exception as exc:
            raise EngineError("audio", f"cannot open microphone {info['name']}: {exc}") from exc
        log.info("microphone: %s @ %d Hz", info["name"], rate)
        zero_s, heard = 0.0, False
        with stream:
            while True:
                data = await queue.get()
                if not heard:
                    if np.any(data):
                        heard, self.issue = True, ""
                    else:
                        zero_s += len(data) / rate
                        if sys.platform == "darwin" and zero_s >= MAC_SILENT_S and not self.issue:
                            log.warning("microphone delivers only zeros: macOS permission denied?")
                            self.issue = MAC_PERMISSION_HINT
                pcm = np.clip(resample(data, rate), -1.0, 1.0)
                yield (pcm * 32767).astype("<i2").tobytes()


def level_dbfs(pcm16: bytes) -> float:
    x = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
    if len(x) == 0:
        return -100.0
    rms = float(np.sqrt(np.mean(x * x)))
    return round(20 * np.log10(max(rms, 1e-5)), 1)
