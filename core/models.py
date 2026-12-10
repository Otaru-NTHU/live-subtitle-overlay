"""Core data models shared by engines, pipeline, hub and store."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

SegmentStatus = Literal["partial", "final"]


class Segment(BaseModel):
    """One spoken sentence. Every change bumps ``rev``; the store keeps every rev."""

    id: int
    rev: int = 0
    status: SegmentStatus = "partial"
    src_text: str = ""
    tr: dict[str, str] = Field(default_factory=dict)
    t_start: float = 0.0
    t_end: float = 0.0
    engine: str = ""


@dataclass(frozen=True)
class ASREvent:
    """Recognition result from an ASR (or E2E) engine.

    ``kind == "partial"`` text may still change; ``"final"`` closes the sentence;
    ``"error"`` reports a non-fatal recognition failure (``text`` is the message).
    ``tr`` is filled only by E2E engines that translate themselves.
    Times are seconds of audio since the stream started.
    """

    kind: Literal["partial", "final", "error"]
    text: str
    t_start: float
    t_end: float
    tr: dict[str, str] = field(default_factory=dict)


@dataclass
class Glossary:
    """Term list: ``source`` term -> per-language rendering."""

    entries: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def load_csv(cls, path: Path) -> "Glossary":
        if not path.exists():
            return cls()
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(f)]
        return cls([r for r in rows if r.get("source")])

    def hints(self) -> list[str]:
        return [e["source"] for e in self.entries]

    def pairs(self, tgt: str) -> list[tuple[str, str]]:
        return [(e["source"], e[tgt]) for e in self.entries if e.get(tgt)]
