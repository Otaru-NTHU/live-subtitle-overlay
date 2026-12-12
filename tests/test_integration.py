"""Real-model pipeline runs over the fixture recordings (no microphone needed).

Skipped when the Whisper model is not downloaded (run core.tools.fetch_models).
Set LSO_WHISPER_DEVICE=cpu to force CPU.
"""

import difflib
import os
from pathlib import Path

import pytest

from core.audio.sources import FileSource
from core.engines.mock import MockMT
from core.pipeline.pipeline import Pipeline, PipelineSettings

FIXTURES = Path(__file__).parent / "fixtures"
MODEL = os.environ.get("LSO_WHISPER_MODEL", "large-v3-turbo")


def models_dir() -> str:
    from core.engines.asr.faster_whisper import default_models_dir

    return str(default_models_dir())


def whisper_available() -> bool:
    try:
        from faster_whisper.utils import download_model

        download_model(MODEL, local_files_only=True, cache_dir=models_dir())
        return True
    except Exception:
        return False


def device() -> tuple[str, str]:
    forced = os.environ.get("LSO_WHISPER_DEVICE")
    if forced == "cpu":
        return "cpu", "int8"
    from core import hw

    return ("cuda", "float16") if hw.detect([Path(models_dir()).parent / "cuda"]).cuda_usable else ("cpu", "int8")


def mlx_available() -> bool:
    try:
        from core.engines.asr.mlx_whisper import model_path

        import mlx_whisper  # noqa: F401

        model_path(MODEL, models_dir(), allow_download=False)
        return True
    except Exception:
        return False


needs_fw = pytest.mark.skipif(not whisper_available(), reason=f"Whisper {MODEL} not downloaded")
needs_mlx = pytest.mark.skipif(not mlx_available(), reason=f"mlx-whisper {MODEL} not available (Apple Silicon only)")


def similarity(a: str, b: str) -> float:
    strip = lambda s: "".join(ch for ch in s if ch.isalnum()).lower()  # noqa: E731
    return difflib.SequenceMatcher(None, strip(a), strip(b)).ratio()


@needs_fw
@pytest.mark.parametrize("name, lang", [("zh_talk", "zh-TW"), ("en_talk", "en")])
async def test_whisper_pipeline_on_fixture(name, lang):
    from core.engines.asr.faster_whisper import FasterWhisperASR

    dev, compute = device()
    asr = FasterWhisperASR(model=MODEL, device=dev, compute_type=compute, models_dir=models_dir(), allow_download=False,
                           cuda_dir=str(Path(models_dir()).parent / "cuda"))
    await check_pipeline(asr, name, lang)


@needs_mlx
@pytest.mark.parametrize("name, lang", [("zh_talk", "zh-TW"), ("en_talk", "en")])
async def test_mlx_whisper_pipeline_on_fixture(name, lang):
    from core.engines.asr.mlx_whisper import MlxWhisperASR

    asr = MlxWhisperASR(model=MODEL, models_dir=models_dir(), allow_download=False)
    await check_pipeline(asr, name, lang)


async def check_pipeline(asr, name, lang):
    segments = {}
    pipeline = Pipeline(
        asr,
        MockMT(mt_delay_ms=0),
        source_lang=lang,
        target_langs=["ja"],
        settings=PipelineSettings(partial_translate="off"),
        on_segment=lambda s: segments.__setitem__(s.id, s),
    )
    await pipeline.start()
    async for chunk in FileSource(FIXTURES / f"{name}.wav", realtime=False).chunks():
        await pipeline.feed(chunk)
    await pipeline.stop()

    finals = [s for s in sorted(segments.values(), key=lambda s: s.id) if s.status == "final"]
    reference = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8").split("\n")
    reference = [r for r in reference if r.strip()]
    assert len(finals) >= len(reference) - 1, [s.src_text for s in finals]
    text = "".join(s.src_text for s in finals)
    assert similarity(text, "".join(reference)) > 0.85, text
    assert all(s.tr.get("ja") for s in finals)  # every final was translated
    if lang == "zh-TW":
        assert not any(ch in text for ch in "们这说时统语"), "simplified characters in output"
