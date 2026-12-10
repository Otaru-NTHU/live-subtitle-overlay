import wave

import numpy as np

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
