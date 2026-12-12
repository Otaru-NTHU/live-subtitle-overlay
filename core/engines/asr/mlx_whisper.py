"""mlx-whisper ASR adapter (Apple Silicon GPU via MLX).

Same streaming behaviour as faster-whisper (VAD regions, LocalAgreement partials,
final on silence) through ``VadChunkedASR``; only load/transcribe differ.

MLX keeps its default GPU stream per thread, so every MLX call (load, warm-up,
decode) runs on one dedicated worker thread.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from core.engines.asr.streaming import VadChunkedASR
from core.engines.asr.whisper_text import fullwidth_punct, make_prompt, whisper_lang
from core.engines.base import EngineError

log = logging.getLogger(__name__)

# Short names -> mlx-community conversions on Hugging Face.
MODEL_REPOS = {
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "base": "mlx-community/whisper-base-mlx",
}


def repo_for(model: str) -> str:
    return MODEL_REPOS.get(model, model)


def model_path(model: str, models_dir: str | None, allow_download: bool) -> str:
    """Local snapshot of the model; downloads it only if allowed."""
    from huggingface_hub import snapshot_download

    repo = repo_for(model)
    if Path(repo).is_dir():
        return repo
    try:
        return snapshot_download(repo, cache_dir=models_dir, local_files_only=True)
    except Exception as local_exc:
        if not allow_download:
            raise EngineError(
                "mlx_whisper", f"model {repo} not downloaded (run core.tools.fetch_models): {local_exc}"
            ) from local_exc
    log.info("downloading mlx-whisper model %s", repo)
    return snapshot_download(repo, cache_dir=models_dir)


class MlxWhisperASR(VadChunkedASR):
    name = "mlx_whisper"

    def __init__(
        self,
        model: str = "large-v3-turbo",
        models_dir: str | None = None,
        allow_download: bool = True,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.model_name = model
        self.models_dir = models_dir
        self.allow_download = allow_download
        self._path: str | None = None
        self._language = "zh"
        self._worker: ThreadPoolExecutor | None = None

    def load(self) -> None:
        if self._worker is None:  # (re)created here so start() after stop() works
            self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx-whisper")
        self._worker.submit(self._load).result()

    def _load(self) -> None:
        try:
            import mlx_whisper  # noqa: F401
        except ImportError as exc:
            raise EngineError(self.name, f"mlx-whisper not installed (Apple Silicon only): {exc}") from exc
        self._language = whisper_lang(self.source_lang)
        self._path = model_path(self.model_name, self.models_dir, self.allow_download)
        # Loads the weights into mlx_whisper's model cache and compiles the Metal kernels.
        self._transcribe(np.zeros(16000, dtype=np.float32), "")
        log.info("mlx-whisper ready: %s", self._path)

    def make_prompt(self) -> str:
        return make_prompt(self.source_lang, self.hints)

    def transcribe(self, audio: np.ndarray, prompt: str) -> str:
        if self._path is None or self._worker is None:
            raise EngineError(self.name, "model not loaded")
        return self._worker.submit(self._transcribe, audio, prompt).result()

    def _transcribe(self, audio: np.ndarray, prompt: str) -> str:
        import mlx_whisper

        result = mlx_whisper.transcribe(
            audio.astype(np.float32, copy=False),
            path_or_hf_repo=self._path,
            language=self._language,
            initial_prompt=prompt or None,
            temperature=0.0,  # greedy, no fallback re-decodes: keeps latency predictable
            condition_on_previous_text=False,
            word_timestamps=False,
            verbose=None,
        )
        text = str(result.get("text", "")).strip()
        return fullwidth_punct(text) if self._language == "zh" else text

    async def stop(self) -> None:
        await super().stop()
        if self._worker is not None:
            self._worker.shutdown(wait=False)
            self._worker = None
