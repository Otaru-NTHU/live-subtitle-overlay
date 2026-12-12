import asyncio
import json

import httpx
import numpy as np
import pytest

from core.audio.sources import load_wav_16k_mono
from core.engines import setup
from core.engines.asr.faster_whisper import fullwidth_punct
from core.engines.asr.streaming import LocalAgreement, VadChunkedASR, common_prefix
from core.engines.base import EngineError
from core.engines.mt.deepl import DeepLMT
from core.engines.mt.ollama import OllamaMT, clean_output
from core.engines.presets import choose, fill_auto
from core.hw import GPU, Hardware
from core.models import Glossary
from core.vad.silero import SileroVAD

FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"


def hw(**kw):
    base = dict(os="windows", arch="x86_64", cpu_cores=8, ram_mb=16000)
    base.update(kw)
    return Hardware(**base)


# ------------------------------------------------------------- presets --


@pytest.mark.parametrize(
    "hardware, tier, mode",
    [
        (hw(nvidia=[GPU("RTX 4080", 16376)], cuda_usable=True), "nvidia_high", "offline"),
        (hw(nvidia=[GPU("RTX 4060 Laptop", 8188)], cuda_usable=True), "nvidia_mid", "offline"),
        (hw(nvidia=[GPU("GTX 1650", 4096)], cuda_usable=True), "nvidia_low", "hybrid"),
        (hw(nvidia=[GPU("RTX 3060", 12288)], cuda_usable=False), "cpu", "hybrid"),  # no CUDA runtime
        (hw(os="macos", arch="arm64", ram_mb=32000), "apple_silicon", "offline"),
        (hw(cpu_cores=4), "cpu", "hybrid"),
    ],
)
def test_preset_tiers(hardware, tier, mode):
    p = choose(hardware)
    assert (p.tier, p.recommended_mode) == (tier, mode)


def test_cpu_preset_turns_off_partial_translation_and_uses_small_models():
    p = choose(hw(cpu_cores=4))
    assert p.pipeline["partial_translate"] == "off"
    assert p.options["faster_whisper"] == {"model": "base", "device": "cpu", "compute_type": "int8"}


def test_fill_auto_keeps_explicit_values():
    assert fill_auto({"model": "medium", "device": "auto"}, {"model": "small", "device": "cpu"}) == {
        "model": "medium",
        "device": "cpu",
    }


def test_auto_hybrid_without_key_falls_back_to_offline():
    preset = choose(hw(cpu_cores=4))
    avail = {"auto": (True, ""), "offline": (True, ""), "hybrid": (False, "尚未設定 deepl 金鑰"), "cloud": (False, "M2")}
    choice = setup.resolve_mode("auto", preset, avail)
    assert choice.effective == "offline"
    assert "deepl" in choice.note


def test_explicit_cloud_falls_back_with_note():
    preset = choose(hw(nvidia=[GPU("x", 16000)], cuda_usable=True))
    avail = {"auto": (True, ""), "offline": (True, ""), "hybrid": (True, ""), "cloud": (False, "M2")}
    choice = setup.resolve_mode("cloud", preset, avail)
    assert choice.effective == "hybrid" and "雲端" in choice.note


def test_apple_silicon_preset_uses_mlx_whisper_turbo():
    p = choose(hw(os="macos", arch="arm64", ram_mb=32000))
    assert p.asr == "mlx_whisper"
    assert p.options["mlx_whisper"] == {"model": "large-v3-turbo"}
    assert choose(hw(cpu_cores=4)).asr == "faster_whisper"


def test_auto_asr_resolves_to_preset_engine_and_explicit_wins():
    mac = choose(hw(os="macos", arch="arm64", ram_mb=32000))
    engines = {"offline": {"asr": "auto", "mt": "ollama"}, "hybrid": {"asr": "faster_whisper", "mt": "deepl"}}
    assert setup.engine_names("offline", engines, mac) == ("mlx_whisper", "ollama")
    assert setup.engine_names("hybrid", engines, mac) == ("faster_whisper", "deepl")
    assert setup.local_asr_name(engines, mac) == "mlx_whisper"


def test_mlx_whisper_gets_vad_and_segmenting_options(tmp_path):
    from core.config import Config

    mac = choose(hw(os="macos", arch="arm64", ram_mb=32000))
    opts = setup.asr_options("mlx_whisper", Config(user_dir=tmp_path), mac, tmp_path / "models")
    assert opts["model"] == "large-v3-turbo"
    assert opts["models_dir"] == str(tmp_path / "models")
    assert {"vad_threshold", "final_silence_ms", "max_segment_s", "partial_interval_s"} <= opts.keys()
    assert "cuda_dir" not in opts


# --------------------------------------------------- streaming / VAD ---


def test_common_prefix_cjk_and_latin():
    assert common_prefix("大家好歡迎", "大家好啊", cjk=True) == "大家好"
    assert common_prefix("hello wor", "hello world today", cjk=False) == "hello"
    assert common_prefix("hello world", "hello world today", cjk=False) == "hello"


def test_local_agreement_never_drops_committed_text():
    la = LocalAgreement(cjk=True)
    assert la.update("大家好") == "大家好"
    assert la.update("大家好歡迎") == "大家好歡迎"  # "大家好" committed
    shown = la.update("大佳好歡迎來到")  # model rewrote a committed char
    assert shown.startswith("大家好")


class FakeASR(VadChunkedASR):
    name = "fake"

    def __init__(self, **kw):
        self.decodes = []
        super().__init__(vad=lambda audio: [1.0 if np.abs(audio).max() > 0.1 else 0.0], partial_interval_s=0.3, **kw)

    def transcribe(self, audio, prompt):
        self.decodes.append(len(audio))
        return "字" * max(1, round(len(audio) / 16000 * 4))  # 4 chars per second of audio


async def run_fake(asr, pattern):
    """pattern: list of (seconds, loud?) fed as 100 ms chunks."""
    await asr.start("zh-TW", [])
    events = []

    async def consume():
        async for e in asr.events():
            events.append(e)

    task = asyncio.create_task(consume())
    for seconds, loud in pattern:
        for _ in range(round(seconds * 10)):
            chunk = (np.full(1600, 0.5 if loud else 0.0) * 32767).astype("<i2").tobytes()
            await asr.feed(chunk)
            await asyncio.sleep(0)
    await asr.stop()
    await task
    return events


async def test_vad_chunked_partials_then_final_on_silence():
    events = await run_fake(FakeASR(final_silence_ms=500), [(0.5, False), (2.0, True), (1.0, False)])
    kinds = [e.kind for e in events]
    assert "partial" in kinds and kinds[-1] == "final"
    assert kinds.count("final") == 1
    final = events[-1]
    assert 0.1 < final.t_start < 0.5  # includes pre-roll before speech onset
    assert final.t_end > 2.4


async def test_vad_chunked_cuts_long_speech():
    events = await run_fake(FakeASR(max_segment_s=3), [(7.0, True), (1.0, False)])
    assert [e.kind for e in events].count("final") >= 2


async def test_vad_chunked_ignores_clicks():
    events = await run_fake(FakeASR(min_speech_ms=300), [(0.5, False), (0.1, True), (1.0, False)])
    assert events == []


async def test_decode_errors_become_error_events():
    class Broken(FakeASR):
        def transcribe(self, audio, prompt):
            raise RuntimeError("CUDA out of memory")

    events = await run_fake(Broken(), [(1.0, True), (1.0, False)])
    assert any(e.kind == "error" and "out of memory" in e.text for e in events)


def test_silero_vad_finds_speech_in_fixture():
    pcm = load_wav_16k_mono(FIXTURES / "en_talk.wav").astype(np.float32) / 32768
    vad = SileroVAD()
    probs = []
    for i in range(0, len(pcm), 1600):
        probs += vad(pcm[i : i + 1600])
    assert len(probs) == len(pcm) // 512
    speech = sum(p > 0.5 for p in probs) / len(probs)
    assert 0.4 < speech < 0.95  # talk with pauses
    assert max(probs[:3]) < 0.5  # leading silence (~100 ms)


def test_fullwidth_punct_only_next_to_cjk():
    assert fullwidth_punct("大家好,歡迎來到QR Code,謝謝?") == "大家好，歡迎來到QR Code，謝謝？"
    assert fullwidth_punct("version 1,2") == "version 1,2"


# -------------------------------------------------------------- Ollama --


def ollama_transport(replies, seen):
    def handler(request: httpx.Request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
        seen.append(json.loads(request.content))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(200, json={"message": {"content": reply}})

    return httpx.MockTransport(handler)


async def test_ollama_prompt_and_cleanup():
    seen = []
    mt = OllamaMT(client=httpx.AsyncClient(transport=ollama_transport(['<think>\n</think>\n"Hello, everyone."'], seen)))
    glossary = Glossary([{"source": "清華大學", "en": "NTHU"}])
    out = await mt.translate("大家好", "zh-TW", "en", ["前一句"], glossary)
    assert out == "Hello, everyone."
    body = seen[0]
    assert body["think"] is False and body["stream"] is False and body["model"] == "qwen3:8b"
    system, user = body["messages"][0]["content"], body["messages"][1]["content"]
    assert "English" in system and "清華大學 = NTHU" in system
    assert "前一句" in user and user.endswith("大家好")


async def test_ollama_retries_then_raises_engine_error():
    seen = []
    replies = [httpx.ConnectError("refused"), httpx.ConnectError("refused")]
    mt = OllamaMT(retries=1, client=httpx.AsyncClient(transport=ollama_transport(replies, seen)))
    with pytest.raises(EngineError) as info:
        await mt.translate("你好", "zh-TW", "ja", [], Glossary())
    assert info.value.retryable


async def test_ollama_warmup_reports_missing_model():
    mt = OllamaMT(model="qwen3:4b", client=httpx.AsyncClient(transport=ollama_transport([], [])))
    with pytest.raises(EngineError, match="ollama pull qwen3:4b"):
        await mt.warmup()


def test_clean_output():
    assert clean_output("「こんにちは」") == "こんにちは"
    assert clean_output("Translation: Hi") == "Hi"


# --------------------------------------------------------------- DeepL --


async def test_deepl_request_shape_and_free_endpoint():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"translations": [{"text": "大家好"}]})

    mt = DeepLMT(api_key="secret:fx", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = await mt.translate("Hello everyone", "en", "zh-TW", ["Before."], Glossary())
    assert out == "大家好"
    req = seen[0]
    assert req.url.host == "api-free.deepl.com"
    assert req.headers["Authorization"] == "DeepL-Auth-Key secret:fx"
    body = json.loads(req.content)
    assert body["target_lang"] == "ZH-HANT" and body["source_lang"] == "EN" and body["context"] == "Before."


async def test_deepl_auth_error_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403, text="Forbidden")

    mt = DeepLMT(api_key="bad", retries=3, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(EngineError, match="HTTP 403") as info:
        await mt.translate("hi", "en", "ja", [], Glossary())
    assert len(calls) == 1 and not info.value.retryable
    assert "bad" not in str(info.value)  # never leak the key
