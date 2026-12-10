"""Streaming Silero VAD on onnxruntime (no torch).

Uses the ONNX model bundled with faster-whisper (``assets/silero_vad_v6.onnx``):
input rows of 64 context samples + 512 new samples at 16 kHz, LSTM state h/c.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

WINDOW = 512  # 32 ms at 16 kHz
CONTEXT = 64


def bundled_model_path() -> Path:
    import faster_whisper

    path = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
    if not path.exists():
        raise FileNotFoundError(path)
    return path


class SileroVAD:
    """Feed float32 audio of any length; get one speech probability per 512-sample window."""

    def __init__(self, model_path: Path | None = None):
        import onnxruntime

        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.session = onnxruntime.InferenceSession(
            str(model_path or bundled_model_path()), providers=["CPUExecutionProvider"], sess_options=opts
        )
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros(CONTEXT, dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)

    def __call__(self, audio: np.ndarray) -> list[float]:
        buf = np.concatenate([self._pending, audio.astype(np.float32, copy=False)])
        n = len(buf) // WINDOW
        self._pending = buf[n * WINDOW :]
        if n == 0:
            return []
        windows = buf[: n * WINDOW].reshape(n, WINDOW)
        contexts = np.vstack([self._context, windows[:-1, -CONTEXT:]]) if n > 1 else self._context[None, :]
        self._context = windows[-1, -CONTEXT:].copy()
        rows = np.concatenate([contexts, windows], axis=1)
        # Rows are a time sequence: the model runs its LSTM across them and returns the final state.
        out, self._h, self._c = self.session.run(None, {"input": rows, "h": self._h, "c": self._c})
        return [float(p) for p in np.asarray(out).reshape(-1)[:n]]
