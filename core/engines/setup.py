"""Mode resolution and engine construction from config + hardware preset."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.engines import registry
from core.engines.base import ASREngine, EngineError, MTEngine
from core.engines.presets import Preset, fill_auto
from core.secrets import has_key

MODE_LABELS = {"auto": "自動", "offline": "離線", "hybrid": "混合", "cloud": "雲端"}


@dataclass
class ModeChoice:
    effective: str
    note: str = ""


def mode_availability(config_engines: dict[str, Any]) -> dict[str, tuple[bool, str]]:
    """mode -> (available, reason-if-not)."""
    hybrid_mt = config_engines.get("hybrid", {}).get("mt", "deepl")
    out = {"auto": (True, ""), "offline": (True, "")}
    if hybrid_mt in registry.CLOUD_ENGINES and not has_key(hybrid_mt):
        out["hybrid"] = (False, f"尚未設定 {hybrid_mt} 金鑰")
    else:
        out["hybrid"] = (True, "")
    cloud_e2e = config_engines.get("cloud", {}).get("e2e")
    if cloud_e2e not in registry.E2E_ENGINES:
        out["cloud"] = (False, "雲端端對端引擎在 M2 推出")
    else:
        out["cloud"] = (True, "")
    return out


def resolve_mode(requested: str, preset: Preset, availability: dict[str, tuple[bool, str]]) -> ModeChoice:
    wanted = preset.recommended_mode if requested == "auto" else requested
    ok, reason = availability.get(wanted, (False, "未知的模式"))
    if ok:
        return ModeChoice(wanted)
    # Fall back towards offline, which needs nothing but local models.
    label = MODE_LABELS.get(wanted, wanted)
    for fallback in ("hybrid", "offline"):
        if fallback != wanted and availability.get(fallback, (False, ""))[0]:
            return ModeChoice(fallback, f"{label}模式無法使用（{reason}），改用{MODE_LABELS[fallback]}模式")
    raise EngineError("core", f"no usable mode ({reason})")


def local_asr_name(config_engines: dict[str, Any], preset: Preset) -> str:
    """The local ASR engine of offline mode ("auto" -> the hardware preset's choice)."""
    name = config_engines.get("offline", {}).get("asr", "auto")
    return preset.asr if name == "auto" else name


def engine_names(mode: str, config_engines: dict[str, Any], preset: Preset) -> tuple[str, str]:
    if mode == "mock":
        return "mock", "mock"
    section = config_engines.get(mode, {})
    if mode == "cloud":
        raise EngineError("core", "cloud mode is not implemented yet")
    asr = section.get("asr", "auto")
    return (preset.asr if asr == "auto" else asr), section["mt"]


def asr_options(name: str, config: Any, preset: Preset, models_dir: Path) -> dict[str, Any]:
    options = dict(config.get(f"engines.options.{name}", {}) or {})
    options = fill_auto(options, preset.options.get(name, {}))
    if name in registry.STREAMING_ASR:
        vad = config.get("engines.options.vad", {}) or {}
        options.setdefault("models_dir", str(models_dir))
        if name == "faster_whisper":
            options.setdefault("cuda_dir", str(models_dir.parent / "cuda"))
        options["vad_threshold"] = vad.get("threshold", 0.5)
        options["preroll_ms"] = vad.get("preroll_ms", 300)
        options["min_speech_ms"] = vad.get("min_speech_ms", 200)
        options["final_silence_ms"] = config.get("pipeline.final_silence_ms", 500)
        options["max_segment_s"] = config.get("pipeline.max_segment_s", 12)
    return options


def mt_options(name: str, config: Any, preset: Preset) -> dict[str, Any]:
    options = dict(config.get(f"engines.options.{name}", {}) or {})
    return fill_auto(options, preset.options.get(name, {}))


def build(mode: str, config: Any, preset: Preset, models_dir: Path) -> tuple[ASREngine, MTEngine, str]:
    asr_name, mt_name = engine_names(mode, config.get("engines", {}), preset)
    a_opts = asr_options(asr_name, config, preset, models_dir)
    m_opts = mt_options(mt_name, config, preset)
    asr = registry.create_asr(asr_name, a_opts)
    mt = registry.create_mt(mt_name, m_opts)
    detail_parts = []
    if "model" in a_opts:
        device = a_opts.get("device", "gpu" if asr_name == "mlx_whisper" else "")
        detail_parts.append(f"{asr_name} {a_opts['model']}（{device}）")
    else:
        detail_parts.append(asr_name)
    detail_parts.append(f"{mt_name} {m_opts['model']}" if "model" in m_opts else mt_name)
    return asr, mt, " → ".join(detail_parts)
