"""Engine registry: name -> factory. Add a new adapter by registering it here."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

from core.engines.base import ASREngine, EngineError, MTEngine

# name -> "module:factory". Imported lazily so heavy SDKs load only when used.
ASR_ENGINES: dict[str, str] = {
    "mock": "core.engines.mock:MockASR",
    "faster_whisper": "core.engines.asr.faster_whisper:FasterWhisperASR",
    "mlx_whisper": "core.engines.asr.mlx_whisper:MlxWhisperASR",
}
# ASR engines built on VadChunkedASR: they take the VAD / segmenting options.
STREAMING_ASR = {"faster_whisper", "mlx_whisper"}
MT_ENGINES: dict[str, str] = {
    "mock": "core.engines.mock:MockMT",
    "ollama": "core.engines.mt.ollama:OllamaMT",
    "deepl": "core.engines.mt.deepl:DeepLMT",
}
# Engines that run on a cloud service (need a key and network).
CLOUD_ENGINES = {"deepl"}
E2E_ENGINES: dict[str, str] = {}


def _load(table: dict[str, str], kind: str, name: str) -> Callable[..., Any]:
    target = table.get(name)
    if target is None:
        raise EngineError(name, f"unknown {kind} engine (registered: {', '.join(sorted(table))})")
    module_name, _, attr = target.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise EngineError(name, f"cannot import adapter: {exc}") from exc
    return getattr(module, attr)


def create_asr(name: str, options: dict[str, Any]) -> ASREngine:
    return _load(ASR_ENGINES, "ASR", name)(**options)


def create_mt(name: str, options: dict[str, Any]) -> MTEngine:
    return _load(MT_ENGINES, "MT", name)(**options)


def available() -> dict[str, list[str]]:
    return {"asr": sorted(ASR_ENGINES), "mt": sorted(MT_ENGINES), "e2e": sorted(E2E_ENGINES)}
