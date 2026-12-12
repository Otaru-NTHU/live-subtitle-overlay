"""Runtime: owns config, engines, pipeline, hub, store and the live state."""

from __future__ import annotations

import asyncio
import copy
import logging
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import WebSocket

from core import __version__, hw
from core import secrets as secret_store
from core.assets import AssetManager
from core.audio.sources import AudioSource, FileSource, SilenceSource
from core.config import Config
from core.engines import presets, setup
from core.engines.base import EngineError
from core.hub import protocol as P
from core.hub.hub import Hub
from core.models import Glossary, Segment
from core.pipeline.pipeline import Pipeline, PipelineSettings
from core.store.sqlite_store import SessionStore
from core.style import apply_patch, normalize

log = logging.getLogger(__name__)

OVERLAY_SNAPSHOT_LINES = 3
LEVEL_INTERVAL_S = 0.1


def hardware_summary(h: hw.Hardware) -> str:
    parts = [f"{g.name}（{round(g.vram_mb / 1024)} GB）" for g in h.nvidia]
    if h.apple_silicon:
        parts.append("Apple Silicon")
    if not parts:
        parts.append("無 NVIDIA 顯卡")
    parts.append(f"{h.cpu_cores} 執行緒")
    if h.ram_mb:
        parts.append(f"{round(h.ram_mb / 1024)} GB 記憶體")
    return "、".join(parts)


class Runtime:
    def __init__(
        self,
        config: Config,
        *,
        mock: bool = False,
        audio_file: Path | None = None,
        realtime: bool = True,
        store_path: Path | None = None,
        hardware: hw.Hardware | None = None,
    ):
        self.config = config
        self.mock = mock
        self.audio_file = audio_file
        self.realtime = realtime
        self.session_id = secrets.token_urlsafe(6)
        self.hub = Hub()
        self.store = SessionStore(store_path or config.data_dir / "sessions.db")
        self.models_dir = config.user_dir / "models"

        self.paused = False
        self.visible = bool(config.get("overlay.visible", True))
        self.edit_mode = False
        self.source_lang: str = config.get("session.source_lang", "zh-TW")
        self.projection_lang: str = config.get("session.projection_lang", "en")
        self.fallback_active = False
        self.last_latency_ms: float | None = None
        self.displays: list[P.Display] = []
        self.display_id: int | None = config.get("overlay.display_id")
        self.profile: str = config.get("overlay.profile", "default")
        if self.profile not in self.profiles():
            self.profile = "default"
        self.style: dict[str, Any] = self._load_style(self.profile)

        self.segments: OrderedDict[int, Segment] = OrderedDict()
        self.history_size = int(config.get("pipeline.history_size", 50))
        self.overlay_cleared_upto = 0

        self.cuda_dir = config.user_dir / "cuda"
        self.hardware = hardware or hw.detect([self.cuda_dir])
        self.preset = presets.choose(self.hardware)
        self.requested_mode = "mock" if mock else str(config.get("engines.mode", "auto"))
        self.mode = "mock" if mock else "offline"
        self.mode_note = ""
        self.asr_name = self.mt_name = ""
        self.engine_status = "loading"
        self.engine_detail = ""
        self.glossary = Glossary.load_csv(config.user_dir / "glossary.csv")

        self.audio_device: str | None = config.get("audio.device")
        self.mic_devices: list[P.MicDevice] = []
        self.audio_error = ""
        self.pipeline: Pipeline | None = None
        self._audio_task: asyncio.Task | None = None
        self._engine_task: asyncio.Task | None = None
        self._switch_lock = asyncio.Lock()
        self.assets = AssetManager(
            config.user_dir,
            whisper_model=lambda: setup.asr_options(self._local_asr(), config, self.preset, self.models_dir)["model"],
            whisper_engine=lambda: self._local_asr(),
            ollama_model=lambda: setup.mt_options("ollama", config, self.preset)["model"],
            ollama_host=config.get("engines.options.ollama.host", "http://127.0.0.1:11434"),
            hardware=lambda: self.hardware,
            on_change=self._assets_changed,
        )
        self._assets_cache: tuple[float, list[P.AssetInfo]] = (0.0, [])
        self._asset_tasks: set[asyncio.Task] = set()
        self._last_level_at = 0.0

    def _local_asr(self) -> str:
        return setup.local_asr_name(self.config.get("engines", {}), self.preset)

    # ------------------------------------------------------------ lifecycle --

    async def start(self) -> None:
        self.store.start_session(
            self.session_id,
            self.source_lang,
            {"requested_mode": self.requested_mode, "hardware": self.hardware.to_dict(), "preset": self.preset.tier},
        )
        self.refresh_mic_devices()
        if not self.mock:
            await self.assets.refresh_ollama()
        # Load engines in the background so the UI is usable during model loading.
        self._engine_task = asyncio.create_task(self.switch_mode(self.requested_mode), name="engines")

    async def stop(self) -> None:
        if self._engine_task and not self._engine_task.done():
            self._engine_task.cancel()
        await self._stop_audio()
        if self.pipeline:
            await self.pipeline.stop()
        self.store.close()

    async def wait_ready(self, timeout: float = 600) -> None:
        """For tests and tools: wait for the first engine load to finish."""
        if self._engine_task:
            await asyncio.wait_for(asyncio.shield(self._engine_task), timeout)

    # -------------------------------------------------------------- engines --

    async def switch_mode(self, requested: str) -> None:
        async with self._switch_lock:
            await self._switch_mode(requested)

    async def _switch_mode(self, requested: str) -> None:
        engines_cfg = self.config.get("engines", {})
        if self.mock:
            choice = setup.ModeChoice("mock")
        else:
            try:
                choice = setup.resolve_mode(requested, self.preset, setup.mode_availability(engines_cfg))
            except EngineError as exc:
                await self._engine_failed(str(exc))
                return
        self.requested_mode = requested
        self.mode, self.mode_note = choice.effective, choice.note
        self.engine_status, self.engine_detail = "loading", "載入模型中…"
        await self.broadcast_state()

        await self._stop_audio()
        old = self.pipeline
        self.pipeline = None
        if old:
            await old.stop()

        try:
            asr, mt, detail = setup.build(self.mode, self.config, self.preset, self.models_dir)
            self.asr_name, self.mt_name = asr.name, mt.name
            self.engine_detail = f"{detail}（載入中…）"
            await self.broadcast_state()
            pipeline = Pipeline(
                asr, mt,
                source_lang=self.source_lang,
                target_langs=self.compute_targets(),
                settings=PipelineSettings.from_config(self.config.get("pipeline", {}), self.preset.pipeline),
                glossary=self.glossary,
                on_segment=self.on_segment,
                on_event=self.on_engine_event,
                on_latency=self.on_latency,
                start_id=old.next_id if old else max(self.segments, default=0) + 1,
            )  # fmt: skip
            pipeline.paused = self.paused
            # ASR first: its GPU allocation then can't disturb an LLM that was just warmed.
            await pipeline.start()
            if warmup := getattr(mt, "warmup", None):
                await warmup()
        except EngineError as exc:
            await self._engine_failed(str(exc))
            return
        self.pipeline = pipeline
        self.engine_status, self.engine_detail = "ready", detail
        await self.on_engine_event("engine_ready", f"{self.asr_name}+{self.mt_name}", f"{self.mode}: {detail}")
        self._audio_task = asyncio.create_task(self._audio_loop(), name="audio")
        await self.broadcast_state()

    async def _engine_failed(self, message: str) -> None:
        self.engine_status, self.engine_detail = "error", message
        await self.on_engine_event("engine_error", self.asr_name or "core", message)
        await self.broadcast_state()

    # ---------------------------------------------------------------- audio --

    def audio_source_kind(self) -> str:
        if self.audio_file:
            return "file"
        return "mock" if self.mock else "mic"

    def make_source(self) -> AudioSource:
        chunk_ms = int(self.config.get("audio.chunk_ms", 100))
        if self.audio_file:
            return FileSource(self.audio_file, chunk_ms=chunk_ms, realtime=self.realtime)
        if self.mock:
            return SilenceSource(chunk_ms=chunk_ms)
        from core.audio.mic import MicSource

        return MicSource(self.audio_device, chunk_ms=chunk_ms)

    async def _audio_loop(self) -> None:
        first = True
        source = self.make_source()
        try:
            async for chunk in source.chunks():
                if first and self.audio_error:
                    first, self.audio_error = False, ""
                    await self.broadcast_state()
                first = False
                issue = getattr(source, "issue", "")
                if issue != self.audio_error:  # e.g. macOS mic permission (zeros, no error)
                    self.audio_error = issue
                    if issue:
                        await self.on_engine_event("audio_error", "audio", issue)
                    await self.broadcast_state()
                if self.pipeline:
                    await self.pipeline.feed(chunk)
                await self._maybe_send_level(chunk)
            log.info("audio source ended")
            if self.pipeline:  # flush the last sentence
                await self.pipeline.stop()
        except EngineError as exc:
            self.audio_error = str(exc)
            await self.on_engine_event("audio_error", exc.engine, str(exc))
            await self.broadcast_state()

    async def _stop_audio(self) -> None:
        task, self._audio_task = self._audio_task, None
        if task:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _maybe_send_level(self, chunk: bytes) -> None:
        now = time.monotonic()
        if not self.hub.controls or now - self._last_level_at < LEVEL_INTERVAL_S:
            return
        self._last_level_at = now
        from core.audio.mic import level_dbfs

        await self.hub.to_controls(P.AudioLevelMsg(dbfs=level_dbfs(chunk)))

    def refresh_mic_devices(self) -> None:
        if self.audio_source_kind() != "mic":
            self.mic_devices = []
            return
        from core.audio.mic import list_input_devices

        self.mic_devices = [P.MicDevice(**d) for d in list_input_devices()]

    async def select_mic(self, device: str | None) -> None:
        self.audio_device = device or None
        self.config.set_user("audio.device", self.audio_device)
        if self.pipeline and self.audio_source_kind() == "mic":
            await self._stop_audio()
            self._audio_task = asyncio.create_task(self._audio_loop(), name="audio")

    # --------------------------------------------------------------- assets --

    def asset_infos(self, fresh: bool = False) -> list[P.AssetInfo]:
        if self.mock:
            return []
        stamp, cached = self._assets_cache
        if fresh or time.monotonic() - stamp > 2 or any(a.busy for a in cached):
            cached = [P.AssetInfo(**vars(a)) for a in self.assets.status()]
            self._assets_cache = (time.monotonic(), cached)
        return cached

    async def _assets_changed(self) -> None:
        self._assets_cache = (0.0, [])
        await self.broadcast_state()

    async def download_asset(self, asset: str) -> None:
        ok = await self.assets.download(asset)
        if not ok:
            return
        if asset == "cuda":
            # New GPU runtime: re-detect, pick the GPU preset, reload engines.
            self.hardware = hw.detect([self.cuda_dir])
            self.preset = presets.choose(self.hardware)
            self._assets_cache = (0.0, [])
            await self.on_engine_event("config", "core", f"GPU 加速元件已安裝：{self.preset.label}")
            await self.switch_mode(self.requested_mode)
        elif self.engine_status == "error":
            await self.switch_mode(self.requested_mode)

    # ------------------------------------------------------------- pipeline --

    def compute_targets(self) -> list[str]:
        cap = int(self.config.get("pipeline.max_audience_langs", 5))
        counts = self.hub.audience_counts()
        audience = sorted(counts, key=lambda lang: -counts[lang])[:cap]
        return list(dict.fromkeys([self.projection_lang, *audience]))

    def refresh_targets(self) -> None:
        if self.pipeline:
            self.pipeline.set_targets(self.compute_targets())

    async def on_segment(self, seg: Segment) -> None:
        self.segments[seg.id] = seg
        self.segments.move_to_end(seg.id)
        while len(self.segments) > self.history_size:
            self.segments.popitem(last=False)
        self.store.add_revision(self.session_id, seg)

        await self.hub.to_controls(P.ControlSegmentMsg(segment=seg))
        line = P.overlay_line(seg, self.projection_lang)
        if line and seg.id > self.overlay_cleared_upto:
            await self.hub.to_overlays(P.OverlaySegmentMsg(line=line))
        for lang in set(self.hub.audience.values()):
            if lang and (aline := P.audience_line(seg, lang)):
                await self.hub.to_audience(lang, P.AudienceSegmentMsg(line=aline))

    async def on_engine_event(self, kind: str, engine: str, detail: str) -> None:
        level = logging.INFO if kind in ("engine_ready", "pause", "resume", "config") else logging.WARNING
        log.log(level, "engine event %s %s: %s", kind, engine, detail)
        self.store.add_engine_event(self.session_id, kind, engine, detail)
        await self.hub.to_controls(P.EngineEventMsg(kind=kind, engine=engine, detail=detail, ts=time.time()))

    async def on_latency(self, seg_id: int, ms: float) -> None:
        self.last_latency_ms = round(ms, 1)
        self.store.add_latency(self.session_id, seg_id, ms)
        await self.broadcast_state()

    # ---------------------------------------------------------------- views --

    def profiles(self) -> list[str]:
        return sorted(self.config.get("profiles", {}) or {"default": {}})

    def _load_style(self, name: str) -> dict[str, Any]:
        return normalize(copy.deepcopy(self.config.get(f"profiles.{name}", {}) or {}))

    def state(self) -> P.State:
        availability = {} if self.mock else setup.mode_availability(self.config.get("engines", {}))
        return P.State(
            session_id=self.session_id,
            paused=self.paused,
            visible=self.visible,
            edit_mode=self.edit_mode,
            source_lang=self.source_lang,
            projection_lang=self.projection_lang,
            target_langs=list(self.config.get("session.target_langs", [])),
            languages=dict(self.config.get("languages", {})),
            mode=self.mode,
            requested_mode=self.requested_mode,
            modes=[P.ModeOption(id=m, available=ok, reason=why) for m, (ok, why) in availability.items()],
            mode_note=self.mode_note,
            asr_engine=self.asr_name,
            mt_engine=self.mt_name,
            engine_status=self.engine_status,
            engine_detail=self.engine_detail,
            hardware=P.HardwareInfo(
                summary=hardware_summary(self.hardware),
                tier=self.preset.tier,
                tier_label=self.preset.label,
                recommended_mode=self.preset.recommended_mode,
                note=self.preset.note,
                detail=self.hardware.to_dict(),
            ),
            audio_source=self.audio_source_kind(),
            mic_devices=self.mic_devices,
            audio_device=self.audio_device,
            audio_error=self.audio_error,
            assets=self.asset_infos(),
            api_keys={} if self.mock else {"deepl": secret_store.has_key("deepl")},
            app_version=__version__,
            fallback_active=self.fallback_active,
            last_latency_ms=self.last_latency_ms,
            audience_counts=self.hub.audience_counts(),
            displays=self.displays,
            display_id=self.effective_display_id(),
            profile=self.profile,
            profiles=self.profiles(),
            hotkeys=dict(self.config.get("hotkeys", {})),
        )

    def effective_display_id(self) -> int | None:
        ids = [d.id for d in self.displays]
        if self.display_id in ids:
            return self.display_id
        if not self.displays:
            return self.display_id
        # Default: a non-primary monitor (the projector), else the primary one.
        secondary = [d.id for d in self.displays if not d.primary]
        return secondary[0] if secondary else ids[0]

    def overlay_lines(self) -> list[P.OverlayLine]:
        lines = [
            line
            for seg in self.segments.values()
            if seg.id > self.overlay_cleared_upto and (line := P.overlay_line(seg, self.projection_lang))
        ]
        return lines[-OVERLAY_SNAPSHOT_LINES:]

    def audience_lines(self, lang: str) -> list[P.AudienceLine]:
        return [line for seg in self.segments.values() if (line := P.audience_line(seg, lang))]

    # ------------------------------------------------------------ broadcast --

    async def broadcast_state(self) -> None:
        msg = P.StateMsg(state=self.state())
        await asyncio.gather(self.hub.to_controls(msg), self.hub.to_overlays(msg))

    async def broadcast_style(self) -> None:
        msg = P.StyleMsg(profile=self.profile, style=self.style)
        await asyncio.gather(self.hub.to_controls(msg), self.hub.to_overlays(msg))

    async def broadcast_overlay_snapshot(self) -> None:
        await self.hub.to_overlays(P.OverlaySnapshotMsg(lines=self.overlay_lines()))

    async def greet(self, ws: WebSocket, role: P.Role) -> None:
        await self.hub.send(ws, P.Hello(role=role, session_id=self.session_id))
        if role == "audience":
            return
        await self.hub.send(ws, P.StateMsg(state=self.state()))
        await self.hub.send(ws, P.StyleMsg(profile=self.profile, style=self.style))
        if role == "overlay":
            await self.hub.send(ws, P.OverlaySnapshotMsg(lines=self.overlay_lines()))
        else:
            await self.hub.send(ws, P.ControlSnapshotMsg(segments=list(self.segments.values())))

    # ------------------------------------------------------------- commands --

    async def handle_control(self, cmd: Any) -> None:
        match cmd:
            case P.SetPaused(paused=paused):
                await self._set_paused(paused)
            case P.TogglePaused():
                await self._set_paused(not self.paused)
            case P.SetVisible(visible=visible):
                self.visible = visible
            case P.ToggleVisible():
                self.visible = not self.visible
            case P.SetProjectionLang(lang=lang):
                await self._set_projection(lang)
                return
            case P.CycleLang():
                langs = list(self.config.get("session.target_langs", [])) or [self.projection_lang]
                i = langs.index(self.projection_lang) if self.projection_lang in langs else -1
                await self._set_projection(langs[(i + 1) % len(langs)])
                return
            case P.SetSourceLang(lang=lang):
                # Source language is fixed per talk; takes effect on next core start.
                self.config.set_user("session.source_lang", lang)
                await self.on_engine_event("config", "core", f"source_lang={lang} (restart to apply)")
            case P.Clear():
                self.overlay_cleared_upto = max(self.segments, default=0)
                await self.broadcast_overlay_snapshot()
                return
            case P.SetEditMode(on=on):
                await self._set_edit_mode(on)
            case P.ToggleEditMode():
                await self._set_edit_mode(not self.edit_mode)
            case P.FontStep(delta=delta):
                step = int(self.config.get("font_step_px", 4)) * delta
                size = self.style["text"]["font_size_px"] + step
                self.style = apply_patch(self.style, {"text": {"font_size_px": max(12, min(240, size))}})
                self.save_style()
                await self.broadcast_style()
                return
            case P.UpdateStyle(patch=patch):
                self.style = apply_patch(self.style, patch)
                await self.broadcast_style()
                return
            case P.SaveStyle():
                self.save_style()
                return
            case P.SelectProfile(profile=name):
                if name not in self.profiles():
                    raise ValueError(f"unknown profile: {name}")
                self.profile = name
                self.style = self._load_style(name)
                self.config.set_user("overlay.profile", name)
                await self.broadcast_style()
            case P.DuplicateProfile(name=name):
                self._create_profile(name, self.style)
            case P.ImportProfile(name=name, style=style):
                self._create_profile(name, normalize(style))
            case P.ShellDisplays(displays=displays):
                self.displays = displays
            case P.SelectDisplay(display_id=display_id):
                self.display_id = display_id
                self.config.set_user("overlay.display_id", display_id)
            case P.SetMode(mode=mode):
                if self.mock:
                    raise ValueError("mock mode: engines cannot be switched")
                if mode not in presets.MODES:
                    raise ValueError(f"unknown mode: {mode}")
                self.config.set_user("engines.mode", mode)
                self._engine_task = asyncio.create_task(self.switch_mode(mode), name="engines")
                return
            case P.SelectMic(device=device):
                await self.select_mic(device)
            case P.RefreshDevices():
                self.refresh_mic_devices()
            case P.DownloadAsset(asset=asset):
                task = asyncio.create_task(self.download_asset(asset), name=f"download-{asset}")
                self._asset_tasks.add(task)
                task.add_done_callback(self._asset_tasks.discard)
                return
            case P.RefreshAssets():
                await self.assets.refresh_ollama()
                self.asset_infos(fresh=True)
            case P.SetApiKey(engine=engine, key=key):
                await asyncio.to_thread(secret_store.set_key, engine, key.strip())
                await self.on_engine_event("config", "core", f"{engine} 金鑰已存入系統鑰匙圈")
                if self.requested_mode in ("auto", "hybrid") and not self.mock:
                    self._engine_task = asyncio.create_task(self.switch_mode(self.requested_mode), name="engines")
            case P.DeleteApiKey(engine=engine):
                await asyncio.to_thread(secret_store.delete_key, engine)
                await self.on_engine_event("config", "core", f"{engine} 金鑰已刪除")
                if not self.mock and self.mode == "hybrid":
                    self._engine_task = asyncio.create_task(self.switch_mode(self.requested_mode), name="engines")
        await self.broadcast_state()

    async def handle_overlay(self, cmd: Any) -> None:
        if not self.edit_mode:
            raise ValueError("overlay may only update style in edit mode")
        if set(cmd.patch) - {"position"}:
            raise ValueError("overlay may only change position")
        await self.handle_control(cmd)

    async def handle_audience(self, ws: WebSocket, cmd: P.AudienceSetLang) -> None:
        self.hub.audience[ws] = cmd.lang
        self.refresh_targets()
        await self.hub.send(ws, P.AudienceSnapshotMsg(lines=self.audience_lines(cmd.lang)))
        await self.broadcast_state()

    async def _set_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.pipeline:
            self.pipeline.paused = paused
        await self.on_engine_event("pause" if paused else "resume", "core", "")

    async def _set_projection(self, lang: str) -> None:
        self.projection_lang = lang
        self.refresh_targets()
        await self.broadcast_state()
        await self.broadcast_overlay_snapshot()

    async def _set_edit_mode(self, on: bool) -> None:
        if self.edit_mode and not on:
            self.save_style()
        self.edit_mode = on

    def save_style(self) -> None:
        self.config.set_user(f"profiles.{self.profile}", self.style)

    def _create_profile(self, name: str, style: dict[str, Any]) -> None:
        name = name.strip()
        if not name or name in self.profiles():
            raise ValueError(f"profile name empty or already exists: {name!r}")
        self.config.set_user(f"profiles.{name}", style)
