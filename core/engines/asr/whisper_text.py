"""Text helpers shared by the Whisper-family adapters (faster-whisper, mlx-whisper)."""

from __future__ import annotations

import re

# Whisper language codes for our BCP-47-ish tags.
LANG_MAP = {"zh-TW": "zh", "zh-CN": "zh", "zh": "zh", "en": "en", "ja": "ja", "ko": "ko"}
# Whisper tends to write Simplified Chinese; a Traditional prompt steers it.
TRADITIONAL_PROMPT = "以下是繁體中文的演講逐字稿。"


def whisper_lang(source_lang: str) -> str:
    return LANG_MAP.get(source_lang, source_lang.split("-")[0])


def make_prompt(source_lang: str, hints: list[str]) -> str:
    parts = []
    if source_lang == "zh-TW":
        parts.append(TRADITIONAL_PROMPT)
    if hints:
        parts.append("、".join(hints))
    return " ".join(parts)


_HALF_TO_FULL = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
_CJK_PUNCT = re.compile(r"(?<=[㐀-鿿豈-﫿])([,?!:;])|([,?!:;])(?=[㐀-鿿])")


def fullwidth_punct(text: str) -> str:
    """Whisper writes ASCII punctuation in Chinese; use full-width next to CJK characters."""
    return _CJK_PUNCT.sub(lambda m: _HALF_TO_FULL[m.group(1) or m.group(2)], text)
