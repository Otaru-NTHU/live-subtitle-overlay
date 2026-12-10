"""WebSocket message formats for /ws/overlay, /ws/control, /ws/audience.

Every message is a JSON object with a ``type`` field. See docs/protocol.md.
Bump PROTOCOL_VERSION on any incompatible change.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from core.models import Segment, SegmentStatus

PROTOCOL_VERSION = 1

Role = Literal["overlay", "control", "audience"]


# ---------------------------------------------------------------- views ----


class OverlayLine(BaseModel):
    """What the projection shows for one segment: translation only."""

    id: int
    rev: int
    status: SegmentStatus
    lang: str
    text: str


class AudienceLine(BaseModel):
    id: int
    rev: int
    status: SegmentStatus
    lang: str
    text: str
    src_text: str


class Display(BaseModel):
    id: int
    label: str
    width: int
    height: int
    scale_factor: float = 1.0
    primary: bool = False


class ModeOption(BaseModel):
    id: str  # "auto" | "offline" | "hybrid" | "cloud"
    available: bool
    reason: str = ""  # why it is unavailable (zh-TW)


class HardwareInfo(BaseModel):
    summary: str  # e.g. "NVIDIA GeForce RTX 4080（16 GB）、32 核心、64 GB RAM"
    tier: str
    tier_label: str
    recommended_mode: str
    note: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)


class AssetInfo(BaseModel):
    """A downloadable component (GPU runtime, Whisper model, Ollama model)."""

    id: str
    label: str
    applicable: bool = True
    ready: bool = False
    detail: str = ""
    busy: bool = False
    progress: float | None = None
    action: str = "download"  # "download" | "install_ollama" | "start_ollama"
    error: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class MicDevice(BaseModel):
    name: str
    default: bool = False


class State(BaseModel):
    session_id: str
    paused: bool
    visible: bool
    edit_mode: bool
    source_lang: str
    projection_lang: str
    target_langs: list[str]
    languages: dict[str, str]
    mode: str  # effective: "mock" | "offline" | "hybrid" | "cloud"
    requested_mode: str  # what the user chose, incl. "auto"
    modes: list[ModeOption] = Field(default_factory=list)
    mode_note: str = ""  # why the effective mode differs from the request
    asr_engine: str
    mt_engine: str
    engine_status: Literal["loading", "ready", "error"] = "loading"
    engine_detail: str = ""  # model names, or the error message
    hardware: HardwareInfo | None = None
    audio_source: Literal["mic", "file", "mock"] = "mic"
    mic_devices: list[MicDevice] = Field(default_factory=list)
    audio_device: str | None = None  # None = system default
    audio_error: str = ""  # last microphone failure, cleared when a mic opens
    assets: list[AssetInfo] = Field(default_factory=list)
    api_keys: dict[str, bool] = Field(default_factory=dict)  # engine -> key stored (never the key itself)
    app_version: str = ""
    fallback_active: bool = False
    last_latency_ms: float | None = None
    audience_counts: dict[str, int] = Field(default_factory=dict)
    displays: list[Display] = Field(default_factory=list)
    display_id: int | None = None
    profile: str
    profiles: list[str]
    hotkeys: dict[str, str] = Field(default_factory=dict)


# ------------------------------------------------------ server -> client ----


class Hello(BaseModel):
    type: Literal["hello"] = "hello"
    v: int = PROTOCOL_VERSION
    role: Role
    session_id: str


class StateMsg(BaseModel):
    type: Literal["state"] = "state"
    state: State


class StyleMsg(BaseModel):
    type: Literal["style"] = "style"
    profile: str
    style: dict[str, Any]


class OverlaySegmentMsg(BaseModel):
    type: Literal["segment"] = "segment"
    line: OverlayLine


class OverlaySnapshotMsg(BaseModel):
    """Full replacement of what the overlay shows (connect, language switch, clear)."""

    type: Literal["snapshot"] = "snapshot"
    lines: list[OverlayLine]


class ControlSegmentMsg(BaseModel):
    type: Literal["segment"] = "segment"
    segment: Segment


class ControlSnapshotMsg(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    segments: list[Segment]


class AudienceSegmentMsg(BaseModel):
    type: Literal["segment"] = "segment"
    line: AudienceLine


class AudienceSnapshotMsg(BaseModel):
    type: Literal["snapshot"] = "snapshot"
    lines: list[AudienceLine]


class EngineEventMsg(BaseModel):
    type: Literal["engine_event"] = "engine_event"
    kind: str
    engine: str
    detail: str
    ts: float


class AudioLevelMsg(BaseModel):
    """Microphone level for the control panel meter (~10 per second)."""

    type: Literal["audio_level"] = "audio_level"
    dbfs: float
    speech: bool = False


class ErrorMsg(BaseModel):
    type: Literal["error"] = "error"
    message: str


# ------------------------------------------------------ client -> server ----


class SetPaused(BaseModel):
    type: Literal["set_paused"]
    paused: bool


class TogglePaused(BaseModel):
    type: Literal["toggle_paused"]


class SetVisible(BaseModel):
    type: Literal["set_visible"]
    visible: bool


class ToggleVisible(BaseModel):
    type: Literal["toggle_visible"]


class SetProjectionLang(BaseModel):
    type: Literal["set_projection_lang"]
    lang: str


class CycleLang(BaseModel):
    type: Literal["cycle_lang"]


class SetSourceLang(BaseModel):
    type: Literal["set_source_lang"]
    lang: str


class Clear(BaseModel):
    type: Literal["clear"]


class SetEditMode(BaseModel):
    type: Literal["set_edit_mode"]
    on: bool


class ToggleEditMode(BaseModel):
    type: Literal["toggle_edit_mode"]


class FontStep(BaseModel):
    type: Literal["font_step"]
    delta: int  # +1 / -1 steps of config font_step_px


class UpdateStyle(BaseModel):
    """Deep-merge patch into the active profile's style (not yet saved)."""

    type: Literal["update_style"]
    patch: dict[str, Any]


class SaveStyle(BaseModel):
    type: Literal["save_style"]


class SelectProfile(BaseModel):
    type: Literal["select_profile"]
    profile: str


class DuplicateProfile(BaseModel):
    type: Literal["duplicate_profile"]
    name: str


class ImportProfile(BaseModel):
    type: Literal["import_profile"]
    name: str
    style: dict[str, Any]


class ShellDisplays(BaseModel):
    """Sent by the Electron shell: the monitors it can put an overlay on."""

    type: Literal["shell_displays"]
    displays: list[Display]


class SelectDisplay(BaseModel):
    type: Literal["select_display"]
    display_id: int


class SetMode(BaseModel):
    """Switch engines live: "auto" | "offline" | "hybrid" | "cloud"."""

    type: Literal["set_mode"]
    mode: str


class SelectMic(BaseModel):
    type: Literal["select_mic"]
    device: str | None  # None = system default


class RefreshDevices(BaseModel):
    type: Literal["refresh_devices"]


class DownloadAsset(BaseModel):
    type: Literal["download_asset"]
    asset: Literal["cuda", "whisper", "ollama"]


class RefreshAssets(BaseModel):
    type: Literal["refresh_assets"]


class SetApiKey(BaseModel):
    """Store a cloud engine key in the OS keychain. Never echoed back; state only reports has_key."""

    type: Literal["set_api_key"]
    engine: Literal["deepl"]
    key: str = Field(min_length=8, max_length=200)


class DeleteApiKey(BaseModel):
    type: Literal["delete_api_key"]
    engine: Literal["deepl"]


ControlCommand = Annotated[
    SetPaused
    | TogglePaused
    | SetVisible
    | ToggleVisible
    | SetProjectionLang
    | CycleLang
    | SetSourceLang
    | Clear
    | SetEditMode
    | ToggleEditMode
    | FontStep
    | UpdateStyle
    | SaveStyle
    | SelectProfile
    | DuplicateProfile
    | ImportProfile
    | ShellDisplays
    | SelectDisplay
    | SetMode
    | SelectMic
    | RefreshDevices
    | DownloadAsset
    | RefreshAssets
    | SetApiKey
    | DeleteApiKey,
    Field(discriminator="type"),
]

# The overlay may only move/resize its own box while in edit mode.
OverlayCommand = Annotated[UpdateStyle, Field(discriminator="type")]


class AudienceSetLang(BaseModel):
    type: Literal["set_lang"]
    lang: str


AudienceCommand = Annotated[AudienceSetLang, Field(discriminator="type")]

control_adapter: TypeAdapter[Any] = TypeAdapter(ControlCommand)
overlay_adapter: TypeAdapter[Any] = TypeAdapter(OverlayCommand)
audience_adapter: TypeAdapter[Any] = TypeAdapter(AudienceCommand)


def overlay_line(seg: Segment, lang: str) -> OverlayLine | None:
    text = seg.tr.get(lang)
    if not text:
        return None
    return OverlayLine(id=seg.id, rev=seg.rev, status=seg.status, lang=lang, text=text)


def audience_line(seg: Segment, lang: str) -> AudienceLine | None:
    text = seg.tr.get(lang)
    if not text:
        return None
    return AudienceLine(
        id=seg.id, rev=seg.rev, status=seg.status, lang=lang, text=text, src_text=seg.src_text
    )
