"""Entry point: ``uv run python -m core.main [--mock] [--audio-file PATH]``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
from pathlib import Path

import uvicorn

from core.app import Runtime
from core.config import Config
from core.hub.server import create_app


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="core.main", description="Live Subtitle Overlay core")
    p.add_argument("--mock", action="store_true", help="use MockASR / MockMT (no models needed)")
    p.add_argument("--audio-file", type=Path, help="WAV file used instead of the microphone")
    p.add_argument("--fast", action="store_true", help="feed --audio-file as fast as possible")
    p.add_argument("--host", help="bind address (default from config)")
    p.add_argument("--port", type=int, help="port (default from config)")
    p.add_argument("--user-dir", type=Path, help="user config/data directory")
    p.add_argument("--parent-pid", type=int, help="exit when this process (the Electron shell) dies")
    p.add_argument("--log-level", default="info")
    return p.parse_args(argv)


def watch_parent(pid: int) -> None:
    """Exit if the shell disappears without stopping us (crash, task manager kill)."""

    def run() -> None:
        if sys.platform == "win32":
            import ctypes

            SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
            if handle:
                kernel32.WaitForSingleObject(handle, INFINITE)
        else:
            while os.getppid() != 1 and _pid_alive(pid):
                time.sleep(2)
        logging.getLogger(__name__).warning("shell process %s is gone; exiting", pid)
        os._exit(0)

    threading.Thread(target=run, name="parent-watch", daemon=True).start()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)  # POSIX only: signal 0 just checks existence
        return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.parent_pid:
        watch_parent(args.parent_pid)
    config = Config(user_dir=args.user_dir)
    runtime = Runtime(config, mock=args.mock, audio_file=args.audio_file, realtime=not args.fast)
    app = create_app(runtime)
    host = args.host or config.get("server.host", "127.0.0.1")
    port = args.port or int(config.get("server.port", 8765))
    print(f"core ready: http://127.0.0.1:{port}/control  session={runtime.session_id}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level=args.log_level)


if __name__ == "__main__":
    main()
