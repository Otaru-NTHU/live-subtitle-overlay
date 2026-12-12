"""Downloadable components shown in the control panel's 「模型與元件」 list.

- cuda:    NVIDIA cuBLAS + cuDNN runtime (official PyPI wheels, DLLs only) -> <user>/cuda
- whisper: the Whisper model chosen by config/preset -> <user>/models
- ollama:  the Ollama translation model (needs Ollama installed and running)
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sys
import time
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from core import hw

log = logging.getLogger(__name__)

# Versions verified with ctranslate2 4.9 (CUDA 12 + cuDNN 9). Only DLLs are extracted.
CUDA_WHEELS = [
    ("nvidia-cublas-cu12", "12.9.2.10", ("nvidia/cublas/bin/cublas64_12.dll", "nvidia/cublas/bin/cublasLt64_12.dll")),
    ("nvidia-cudnn-cu12", "9.29.0.40", ("nvidia/cudnn/bin/",)),
]
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"


@dataclass
class AssetStatus:
    id: str
    label: str
    applicable: bool = True
    ready: bool = False
    detail: str = ""
    busy: bool = False
    progress: float | None = None  # 0..1, None = unknown
    action: str = "download"  # "download" | "install_ollama" | "start_ollama" | ""
    error: str = ""
    extra: dict = field(default_factory=dict)


def find_ollama() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    import os

    candidates = []
    if sys.platform == "win32":
        candidates.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Ollama.app/Contents/Resources/ollama"))
    return next((str(c) for c in candidates if c.exists()), None)


def dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


class AssetManager:
    def __init__(
        self,
        user_dir: Path,
        *,
        whisper_model: Callable[[], str],
        ollama_model: Callable[[], str],
        ollama_host: str,
        hardware: Callable[[], hw.Hardware],
        on_change: Callable[[], Awaitable[None]],
        whisper_engine: Callable[[], str] = lambda: "faster_whisper",
    ):
        self.cuda_dir = user_dir / "cuda"
        self.models_dir = user_dir / "models"
        self.whisper_model = whisper_model
        self.whisper_engine = whisper_engine
        self.ollama_model = ollama_model
        self.ollama_host = ollama_host.rstrip("/")
        self.hardware = hardware
        self.on_change = on_change
        self._busy: dict[str, AssetStatus] = {}
        self._errors: dict[str, str] = {}
        self._ollama_state: tuple[bool, bool, set[str]] = (False, False, set())  # installed, running, models
        self._last_push = 0.0

    # ------------------------------------------------------------- status --

    async def refresh_ollama(self) -> None:
        installed = find_ollama() is not None
        running, models = False, set()
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(f"{self.ollama_host}/api/tags", timeout=2)
                running = r.status_code == 200
                models = {m.get("name", "") for m in r.json().get("models", [])}
        except Exception:
            pass
        self._ollama_state = (installed or running, running, models)

    def whisper_ready(self, model: str) -> bool:
        try:
            if self.whisper_engine() == "mlx_whisper":
                from core.engines.asr.mlx_whisper import model_path

                model_path(model, str(self.models_dir), allow_download=False)
                return True
            from faster_whisper.utils import download_model

            download_model(model, local_files_only=True, cache_dir=str(self.models_dir))
            return True
        except Exception:
            return False

    def status(self) -> list[AssetStatus]:
        h = self.hardware()
        out = []

        cuda = AssetStatus("cuda", "GPU 加速元件（NVIDIA CUDA／cuDNN，約 1 GB）")
        cuda.applicable = bool(h.nvidia) and h.os == "windows"
        cuda.ready = h.cuda_libs
        cuda.detail = "已安裝" if cuda.ready else ("有 NVIDIA 顯卡時建議下載" if cuda.applicable else "這台電腦用不到")
        out.append(cuda)

        model = self.whisper_model()
        flavor = "MLX Whisper" if self.whisper_engine() == "mlx_whisper" else "Whisper"
        whisper = AssetStatus("whisper", f"語音辨識模型（{flavor} {model}）")
        whisper.ready = self.whisper_ready(model)
        whisper.detail = "已下載" if whisper.ready else "尚未下載（第一次啟動時也會自動下載）"
        out.append(whisper)

        installed, running, models = self._ollama_state
        name = self.ollama_model()
        ollama = AssetStatus("ollama", f"本機翻譯模型（Ollama {name}）")
        ollama.ready = name in models or f"{name}:latest" in models
        if not installed:
            ollama.action, ollama.detail = "install_ollama", "需要先安裝 Ollama（離線翻譯用；混合模式不需要）"
            ollama.extra["url"] = OLLAMA_DOWNLOAD_URL
        elif not running:
            ollama.action, ollama.detail = "start_ollama", "Ollama 已安裝但沒有執行：請從開始選單開啟 Ollama"
        else:
            ollama.detail = "已下載" if ollama.ready else "尚未下載"
        out.append(ollama)

        for a in out:
            if a.id in self._busy:
                b = self._busy[a.id]
                a.busy, a.progress, a.detail = True, b.progress, b.detail
            a.error = self._errors.get(a.id, "")
        return out

    # ----------------------------------------------------------- download --

    async def download(self, asset: str) -> bool:
        if asset in self._busy:
            return False
        self._errors.pop(asset, None)
        self._busy[asset] = AssetStatus(asset, asset, busy=True, detail="準備下載…")
        await self.on_change()
        try:
            if asset == "cuda":
                await self._download_cuda()
            elif asset == "whisper":
                await self._download_whisper()
            elif asset == "ollama":
                await self._pull_ollama()
            else:
                raise ValueError(f"unknown asset {asset}")
            return True
        except Exception as exc:
            log.exception("download %s failed", asset)
            self._errors[asset] = f"下載失敗：{exc}"
            return False
        finally:
            self._busy.pop(asset, None)
            if asset == "ollama":
                await self.refresh_ollama()
            await self.on_change()

    async def _progress(self, asset: str, progress: float | None, detail: str) -> None:
        b = self._busy[asset]
        b.progress, b.detail = progress, detail
        now = time.monotonic()
        if now - self._last_push >= 0.5:
            self._last_push = now
            await self.on_change()

    async def _download_cuda(self) -> None:
        tmp = self.cuda_dir.parent / "cuda_download"
        tmp.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            files = []
            for package, version, _ in CUDA_WHEELS:
                r = await client.get(f"https://pypi.org/pypi/{package}/{version}/json")
                r.raise_for_status()
                wheel = next(u for u in r.json()["urls"] if u["filename"].endswith("win_amd64.whl"))
                files.append((wheel["url"], wheel["filename"], wheel["size"], wheel["digests"]["sha256"]))
            total = sum(f[2] for f in files)
            done = 0
            for url, filename, size, sha256 in files:
                target = tmp / filename
                if not (target.exists() and target.stat().st_size == size):
                    import hashlib

                    digest = hashlib.sha256()
                    async with client.stream("GET", url, timeout=None) as resp:
                        resp.raise_for_status()
                        with target.open("wb") as f:
                            async for chunk in resp.aiter_bytes(1 << 20):
                                f.write(chunk)
                                digest.update(chunk)
                                done += len(chunk)
                                await self._progress("cuda", done / total * 0.95, f"下載中 {done >> 20} / {total >> 20} MB")
                    if digest.hexdigest() != sha256:
                        target.unlink(missing_ok=True)
                        raise RuntimeError(f"{filename} 檢查碼不符，請重試")
                else:
                    done += size
        await self._progress("cuda", 0.97, "解壓縮中…")
        await asyncio.to_thread(self._extract_cuda, tmp)
        shutil.rmtree(tmp, ignore_errors=True)

    def _extract_cuda(self, tmp: Path) -> None:
        staging = self.cuda_dir.with_name("cuda_staging")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        for package, _version, members in CUDA_WHEELS:
            wheel = next(tmp.glob(f"{package.replace('-', '_')}-*.whl"))
            with zipfile.ZipFile(wheel) as z:
                for name in z.namelist():
                    if name.endswith(".dll") and any(name == m or (m.endswith("/") and name.startswith(m)) for m in members):
                        with z.open(name) as src, (staging / Path(name).name).open("wb") as dst:
                            shutil.copyfileobj(src, dst)
        shutil.rmtree(self.cuda_dir, ignore_errors=True)
        staging.rename(self.cuda_dir)

    async def _download_whisper(self) -> None:
        model = self.whisper_model()
        if self.whisper_engine() == "mlx_whisper":
            from core.engines.asr.mlx_whisper import model_path

            job = asyncio.to_thread(model_path, model, str(self.models_dir), True)
        else:
            from faster_whisper.utils import download_model

            job = asyncio.to_thread(download_model, model, cache_dir=str(self.models_dir))
        task = asyncio.create_task(job)
        while not task.done():
            mb = dir_size(self.models_dir) >> 20
            await self._progress("whisper", None, f"下載中（模型資料夾 {mb} MB）")
            await asyncio.sleep(1)
        await task

    async def _pull_ollama(self) -> None:
        model = self.ollama_model()
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{self.ollama_host}/api/pull", json={"model": model, "stream": True}) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if "error" in msg:
                        raise RuntimeError(msg["error"])
                    total, completed = msg.get("total"), msg.get("completed")
                    pct = completed / total if total and completed is not None else None
                    detail = msg.get("status", "")
                    if total and completed is not None:
                        detail = f"下載中 {completed >> 20} / {total >> 20} MB"
                    await self._progress("ollama", pct, detail)
