import wave

import numpy as np
import pytest

from core.audio.sources import FileSource, load_wav_16k_mono


def write_wav(path, data: np.ndarray, rate: int, channels: int):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.astype("<i2").tobytes())


def test_resample_stereo_44k_to_16k_mono(tmp_path):
    t = np.arange(44100) / 44100
    tone = (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16)
    stereo = np.stack([tone, tone], axis=1).reshape(-1)
    p = tmp_path / "a.wav"
    write_wav(p, stereo, 44100, 2)
    pcm = load_wav_16k_mono(p)
    assert pcm.dtype == np.dtype("<i2")
    assert abs(len(pcm) - 16000) <= 1
    assert 9000 < np.abs(pcm).max() <= 10001


async def test_file_source_fast_chunks(tmp_path):
    p = tmp_path / "b.wav"
    write_wav(p, np.zeros(16000, dtype=np.int16), 16000, 1)
    src = FileSource(p, chunk_ms=100, realtime=False, tail_silence_s=0.5)
    chunks = [c async for c in src.chunks()]
    assert sum(len(c) for c in chunks) == (16000 + 8000) * 2
    assert all(len(c) == 3200 for c in chunks)


class _FakeSD:
    """Minimal sounddevice stand-in: one input device that delivers ``block`` forever."""

    def __init__(self, block):
        self.block = block

    def query_hostapis(self, index=None):
        apis = [{"name": "Core Audio", "default_input_device": 0}]
        return apis if index is None else apis[index]

    def query_devices(self, index=None, kind=None):
        dev = {"name": "Fake Mic", "max_input_channels": 1, "hostapi": 0, "default_samplerate": 16000}
        return [dev] if index is None and kind is None else dev

    def InputStream(self, callback, blocksize, **_):  # noqa: N802
        import threading

        block = self.block

        class Stream:
            def __enter__(s):
                s.run = True

                def pump():
                    import time

                    while s.run:
                        callback(np.full((blocksize, 1), block, dtype=np.float32), blocksize, None, None)
                        time.sleep(0.001)

                threading.Thread(target=pump, daemon=True).start()
                return s

            def __exit__(s, *a):
                s.run = False

        return Stream()


@pytest.mark.parametrize("level, expect_issue", [(0.0, True), (0.01, False)])
async def test_mic_flags_digital_silence_on_macos(monkeypatch, level, expect_issue):
    import sys

    from core.audio import mic

    monkeypatch.setitem(sys.modules, "sounddevice", _FakeSD(level))
    monkeypatch.setattr(mic.sys, "platform", "darwin")
    src = mic.MicSource(chunk_ms=100)
    n = 0
    async for _ in src.chunks():
        n += 1
        if n >= 25:  # 2.5 s of audio
            break
    assert bool(src.issue) is expect_issue
    if expect_issue:
        assert "隱私權" in src.issue
