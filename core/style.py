"""Subtitle appearance profile schema (SPEC §4.2). Shared by overlay, preview and audience page."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.config import deep_merge

Anchor = Literal[
    "top-left", "top-center", "top-right",
    "middle-left", "middle-center", "middle-right",
    "bottom-left", "bottom-center", "bottom-right",
]  # fmt: skip


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Position(_M):
    anchor: Anchor = "bottom-center"
    offset_x_pct: float = Field(0, ge=-100, le=100)
    offset_y_pct: float = Field(4, ge=-100, le=100)
    width_pct: float = Field(80, ge=10, le=100)


class Text(_M):
    font_family: str = "Microsoft JhengHei, sans-serif"
    font_size_px: int = Field(48, ge=12, le=240)
    font_weight: int = Field(700, ge=100, le=900)
    color: str = "#ffffff"
    line_height: float = Field(1.3, ge=0.8, le=3)
    align: Literal["left", "center", "right"] = "center"
    max_lines: int = Field(2, ge=1, le=3)


class Readability(_M):
    stroke_color: str = "#000000"
    stroke_width_px: float = Field(3, ge=0, le=20)
    shadow: str = "0 2px 6px rgba(0,0,0,0.8)"
    box_color: str = "#000000"
    box_opacity: float = Field(0.35, ge=0, le=1)
    box_padding_px: int = Field(12, ge=0, le=100)
    box_radius_px: int = Field(8, ge=0, le=100)


class Behavior(_M):
    fade_after_s: float = Field(4, ge=0, le=120)  # 0 = never fade
    partial_opacity: float = Field(0.75, ge=0.1, le=1)
    wrap: Literal["auto", "char", "word"] = "auto"


class SubtitleStyle(_M):
    position: Position = Field(default_factory=Position)
    text: Text = Field(default_factory=Text)
    readability: Readability = Field(default_factory=Readability)
    behavior: Behavior = Field(default_factory=Behavior)


def normalize(style: dict[str, Any]) -> dict[str, Any]:
    """Validate and fill defaults. Raises pydantic.ValidationError on bad values."""
    return SubtitleStyle.model_validate(style).model_dump()


def apply_patch(style: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    return normalize(deep_merge(style, patch))
