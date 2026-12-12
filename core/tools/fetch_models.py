"""Download the offline models for this machine before going to the venue.

    uv run python -m core.tools.fetch_models            # models chosen by the hardware preset
    uv run python -m core.tools.fetch_models --whisper small --ollama qwen3:4b
    uv run python -m core.tools.fetch_models --list      # show the detected hardware and choice only
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from core import hw
from core.config import Config
from core.engines import presets


def preset_choice(config: Config) -> tuple[presets.Preset, str, str, str]:
    from core.engines.setup import local_asr_name

    preset = presets.choose(hw.detect())
    asr = local_asr_name(config.get("engines", {}) or {}, preset)
    wh = presets.fill_auto(config.get(f"engines.options.{asr}", {}) or {}, preset.options.get(asr, {}))
    ol = presets.fill_auto(config.get("engines.options.ollama", {}) or {}, preset.options["ollama"])
    return preset, asr, wh["model"], ol["model"]


def fetch_whisper(model: str, models_dir: str, engine: str = "faster_whisper") -> None:
    print(f"下載 Whisper 模型 {model}（{engine}）→ {models_dir}")
    if engine == "mlx_whisper":
        from core.engines.asr.mlx_whisper import model_path

        path = model_path(model, models_dir, allow_download=True)
    else:
        from faster_whisper.utils import download_model

        path = download_model(model, cache_dir=models_dir)
    print(f"  完成：{path}")


def ollama_running(host: str) -> bool:
    try:
        with urllib.request.urlopen(f"{host}/api/version", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def find_ollama() -> str | None:
    exe = shutil.which("ollama")
    if exe:
        return exe
    candidates = []
    if sys.platform == "win32":
        candidates.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/Ollama.app/Contents/Resources/ollama"))
    return next((str(c) for c in candidates if c.exists()), None)


def fetch_ollama(model: str, host: str) -> bool:
    exe = find_ollama()
    if not exe:
        print("找不到 ollama 指令：請先安裝 Ollama（https://ollama.com），再重新執行。")
        return False
    if not ollama_running(host):
        print(f"Ollama 服務沒有在 {host} 執行：請先開啟 Ollama。")
        return False
    print(f"下載 Ollama 模型 {model}")
    return subprocess.run([exe, "pull", model]).returncode == 0


def main() -> None:
    p = argparse.ArgumentParser(prog="core.tools.fetch_models")
    p.add_argument("--whisper", help="Whisper model (default: hardware preset)")
    p.add_argument("--ollama", help="Ollama model (default: hardware preset)")
    p.add_argument("--skip-whisper", action="store_true")
    p.add_argument("--skip-ollama", action="store_true")
    p.add_argument("--list", action="store_true", help="only show hardware and chosen models")
    args = p.parse_args()

    config = Config()
    preset, asr_engine, whisper_model, ollama_model = preset_choice(config)
    whisper_model = args.whisper or whisper_model
    ollama_model = args.ollama or ollama_model
    print(json.dumps(hw.detect().to_dict(), ensure_ascii=False))
    print(f"硬體等級：{preset.label}；建議模式：{preset.recommended_mode}")
    print(f"Whisper：{whisper_model}（{asr_engine}）；Ollama：{ollama_model}")
    if args.list:
        return

    models_dir = str(config.user_dir / "models")
    ok = True
    if not args.skip_whisper:
        fetch_whisper(whisper_model, models_dir, asr_engine)
    if not args.skip_ollama:
        ok = fetch_ollama(ollama_model, config.get("engines.options.ollama.host", "http://127.0.0.1:11434"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
