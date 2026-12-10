"""FastAPI app: static pages, REST helpers and the three WebSocket endpoints."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter, ValidationError

from core.app import Runtime
from core.engines import registry
from core.hub import protocol as P
from core.hub.hub import is_local

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _quiet_connection_resets() -> None:
    """Windows' proactor loop logs a traceback whenever a browser drops a socket."""
    loop = asyncio.get_running_loop()

    def handler(loop, context):
        if isinstance(context.get("exception"), ConnectionResetError):
            return
        loop.default_exception_handler(context)

    loop.set_exception_handler(handler)


def create_app(runtime: Runtime) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        _quiet_connection_resets()
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = FastAPI(title="Live Subtitle Overlay", lifespan=lifespan)
    app.state.runtime = runtime
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.middleware("http")
    async def no_cache(request, call_next):
        # Pages are local and tiny: always revalidate so updates show up immediately.
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/overlay")
    async def overlay_page():
        return FileResponse(WEB_DIR / "overlay.html")

    @app.get("/control")
    async def control_page():
        return FileResponse(WEB_DIR / "control.html")

    @app.get("/api/health")
    async def health():
        return {"ok": True, "session_id": runtime.session_id, "protocol": P.PROTOCOL_VERSION}

    @app.get("/api/state")
    async def state():
        return runtime.state()

    @app.get("/api/engines")
    async def engines():
        return registry.available()

    @app.get("/api/profiles/{name}")
    async def export_profile(name: str):
        if name not in runtime.profiles():
            return JSONResponse({"error": "not found"}, status_code=404)
        return {"name": name, "style": runtime._load_style(name)}

    async def serve(ws: WebSocket, role: P.Role, adapter: TypeAdapter, handler, register) -> None:
        if role != "audience" and not is_local(ws):
            await ws.close(code=4403, reason="local connections only")
            return
        await ws.accept()
        register(ws)
        await runtime.greet(ws, role)
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    cmd = adapter.validate_json(raw)
                    await handler(ws, cmd)
                except ValidationError as exc:
                    # Never echo input values back (commands may carry an API key).
                    detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_input=False))
                    await runtime.hub.send(ws, P.ErrorMsg(message=f"invalid command: {detail}"))
                except ValueError as exc:
                    await runtime.hub.send(ws, P.ErrorMsg(message=str(exc)))
        except WebSocketDisconnect:
            pass
        finally:
            was_audience = ws in runtime.hub.audience
            runtime.hub.drop(ws)
            if was_audience:
                runtime.refresh_targets()
                await runtime.broadcast_state()

    @app.websocket("/ws/control")
    async def ws_control(ws: WebSocket):
        await serve(
            ws, "control", P.control_adapter,
            lambda _ws, cmd: runtime.handle_control(cmd),
            runtime.hub.controls.add,
        )  # fmt: skip

    @app.websocket("/ws/overlay")
    async def ws_overlay(ws: WebSocket):
        await serve(
            ws, "overlay", P.overlay_adapter,
            lambda _ws, cmd: runtime.handle_overlay(cmd),
            runtime.hub.overlays.add,
        )  # fmt: skip

    @app.websocket("/ws/audience")
    async def ws_audience(ws: WebSocket):
        await serve(
            ws, "audience", P.audience_adapter,
            runtime.handle_audience,
            lambda w: runtime.hub.audience.__setitem__(w, None),
        )  # fmt: skip

    return app
