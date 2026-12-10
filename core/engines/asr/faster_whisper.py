"""faster-whisper (CTranslate2) ASR adapter."""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path

import numpy as np

from core.engines.asr.streaming import VadChunkedASR
from core.engines.base import EngineError

log = logging.getLogger(__name__)
logging.getLogger("faster_whisper").setLevel(logging.WARNING)  # one INFO line per decode

# Whisper language codes for our BCP-47-ish tags.
LANG_MAP = {"zh-TW": "zh", "zh-CN": "zh", "zh": "zh", "en": "en", "ja": "ja", "ko": "ko"}
# Whisper tends to write Simplified Chinese; a Traditional prompt steers it.
TRADITIONAL_PROMPT = "以下是繁體中文的演講逐字稿。"

_dll_dirs_added = False


def add_cuda_dll_dirs(extra: list[Path] | None = None) -> None:
    """Make the CUDA 12 / cuDNN 9 DLLs (pip packages or the user's download) visible to CTranslate2."""
    global _dll_dirs_added
    if _dll_dirs_added or sys.platform != "win32":
        return
    _dll_dirs_added = True
    from core.hw import cuda_lib_dirs

    for d in cuda_lib_dirs(extra):
        os.add_dll_directory(str(d))
        os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


class FasterWhisperASR(VadChunkedASR):
    name = "faster_whisper"

    def __init__(
        self,
        model: str = "large-v3-turbo",
        device: str = "cuda",
        compute_type: str = "float16",
        beam_size: int = 1,
        models_dir: str | None = None,
        allow_download: bool = True,
        cuda_dir: str | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.beam_size = beam_size
        self.models_dir = models_dir
        self.allow_download = allow_download
        self.cuda_dir = cuda_dir
        self._model = None
        self._language = "zh"

    def load(self) -> None:
        if self.device == "cuda":
            add_cuda_dll_dirs([Path(self.cuda_dir)] if self.cuda_dir else None)
        from faster_whisper import WhisperModel

        self._language = LANG_MAP.get(self.source_lang, self.source_lang.split("-")[0])
        kwargs = dict(device=self.device, compute_type=self.compute_type, download_root=self.models_dir)
        try:
            self._model = WhisperModel(self.model_name, local_files_only=True, **kwargs)
        except Exception as local_exc:
            if not self.allow_download:
                raise EngineError(
                    self.name, f"model {self.model_name} not downloaded (run core.tools.fetch_models): {local_exc}"
                ) from local_exc
            log.info("downloading whisper model %s", self.model_name)
            try:
                self._model = WhisperModel(self.model_name, **kwargs)
            except Exception as exc:
                raise EngineError(self.name, f"cannot load {self.model_name} on {self.device}: {exc}") from exc
        # Warm up so the first real sentence is not slow (CUDA kernels, allocator).
        self.transcribe(np.zeros(16000, dtype=np.float32), "")
        log.info("faster-whisper ready: %s on %s/%s", self.model_name, self.device, self.compute_type)

    def make_prompt(self) -> str:
        parts = []
        if self.source_lang == "zh-TW":
            parts.append(TRADITIONAL_PROMPT)
        if self.hints:
            parts.append("、".join(self.hints))
        return " ".join(parts)

    def transcribe(self, audio: np.ndarray, prompt: str) -> str:
        if self._model is None:
            raise EngineError(self.name, "model not loaded")
        segments, _info = self._model.transcribe(
            audio,
            language=self._language,
            initial_prompt=prompt or None,
            beam_size=self.beam_size,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
            temperature=0.0,
        )
        cjk = self._language in ("zh", "ja", "ko")
        text = ("" if cjk else " ").join(s.text.strip() for s in segments).strip()
        return fullwidth_punct(text) if self._language == "zh" else text


_HALF_TO_FULL = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
_CJK_PUNCT = re.compile(r"(?<=[㐀-鿿豈-﫿])([,?!:;])|([,?!:;])(?=[㐀-鿿])")


def fullwidth_punct(text: str) -> str:
    """Whisper writes ASCII punctuation in Chinese; use full-width next to CJK characters."""
    return _CJK_PUNCT.sub(lambda m: _HALF_TO_FULL[m.group(1) or m.group(2)], text)


def default_models_dir() -> Path:
    from core.config import default_user_dir

    return default_user_dir() / "models"
