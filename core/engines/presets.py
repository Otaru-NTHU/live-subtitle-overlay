"""Hardware tier -> recommended engine options and mode.

Only fills options left as "auto" in config, so anything set explicitly wins.
Numbers are starting points; tune them after measuring on real machines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.hw import Hardware

MODES = ("auto", "offline", "hybrid", "cloud")


@dataclass
class Preset:
    tier: str
    label: str  # shown in the control panel (zh-TW)
    recommended_mode: str  # "offline" | "hybrid" | "cloud"
    options: dict[str, dict[str, Any]]
    pipeline: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    asr: str = "faster_whisper"  # local ASR engine used where config says "auto"


def choose(hw: Hardware) -> Preset:
    vram = hw.best_vram_mb
    if hw.cuda_usable and vram >= 10_000:
        return Preset(
            "nvidia_high", f"NVIDIA 高階（{round(vram / 1024)} GB）", "offline",
            {
                "faster_whisper": {"model": "large-v3-turbo", "device": "cuda", "compute_type": "float16"},
                "ollama": {"model": "qwen3:8b"},
            },
        )  # fmt: skip
    if hw.cuda_usable and vram >= 6_000:
        return Preset(
            "nvidia_mid", f"NVIDIA 中階（{round(vram / 1024)} GB）", "offline",
            {
                "faster_whisper": {"model": "large-v3-turbo", "device": "cuda", "compute_type": "int8_float16"},
                "ollama": {"model": "qwen3:4b"},
            },
        )  # fmt: skip
    if hw.cuda_usable:
        return Preset(
            "nvidia_low", f"NVIDIA 入門（{round(vram / 1024)} GB）", "hybrid",
            {
                "faster_whisper": {"model": "large-v3-turbo", "device": "cuda", "compute_type": "int8_float16"},
                "ollama": {"model": "qwen3:1.7b"},
            },
            note="顯示記憶體不足以同時跑辨識和本機翻譯模型，建議翻譯改用雲端。",
        )  # fmt: skip
    if hw.apple_silicon:
        big = hw.ram_mb >= 24_000
        return Preset(
            "apple_silicon", "Apple Silicon", "offline",
            {
                "mlx_whisper": {"model": "large-v3-turbo"},
                # Only used if config pins faster_whisper: it has no Metal backend on macOS.
                "faster_whisper": {"model": "small", "device": "cpu", "compute_type": "int8"},
                "ollama": {"model": "qwen3:8b" if big else "qwen3:4b"},
            },
            pipeline={"partial_tr_interval_ms": 1200},
            note="辨識用 mlx-whisper（Apple 晶片 GPU）。",
            asr="mlx_whisper",
        )  # fmt: skip
    strong_cpu = hw.cpu_cores >= 8
    gpu_hint = (
        "偵測到 NVIDIA 顯卡，但還沒有 GPU 加速元件：在控制台下載後會改用顯卡，速度快很多。"
        if hw.nvidia and hw.os != "macos"
        else ""
    )
    label = "NVIDIA 顯卡（GPU 加速元件未安裝，暫用 CPU）" if gpu_hint else "僅 CPU（無 NVIDIA 顯卡）"
    return Preset(
        "cpu", label, "hybrid",
        {
            "faster_whisper": {"model": "small" if strong_cpu else "base", "device": "cpu", "compute_type": "int8"},
            "ollama": {"model": "qwen3:1.7b"},
        },
        # Translating every partial with a CPU LLM would starve the finals.
        pipeline={"partial_translate": "off"},
        note=gpu_hint or "沒有 NVIDIA 顯卡：辨識用 CPU 小模型，翻譯建議用雲端（混合模式）。",
    )  # fmt: skip


def fill_auto(options: dict[str, Any], preset_options: dict[str, Any]) -> dict[str, Any]:
    """Replace "auto" (or missing) values in an engine's options with the preset's."""
    out = dict(options)
    for key, value in preset_options.items():
        if out.get(key, "auto") == "auto":
            out[key] = value
    return out
