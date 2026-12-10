"""Mock engines for UI / protocol / pipeline tests. No models, no network.

MockASR "speaks" a scripted talk. It advances only on fed audio time, so pausing
(not feeding) stops captions, and tests can drive it deterministically by feeding
bytes. MockMT looks up the scripted translations (prefix-proportional for
partial text) and falls back to tagging unknown text.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from core.models import ASREvent, Glossary

BYTES_PER_SECOND = 16000 * 2  # 16 kHz mono int16

# Scripted talk: each item has the sentence in every supported language.
SCRIPT: list[dict[str, str]] = [
    {
        "zh-TW": "大家好，歡迎來到今天的演講。",
        "en": "Hello everyone, welcome to today's talk.",
        "ja": "皆さんこんにちは、本日の講演へようこそ。",
    },
    {
        "zh-TW": "今天我要介紹即時字幕翻譯系統。",
        "en": "Today I will introduce a live subtitle translation system.",
        "ja": "今日はリアルタイム字幕翻訳システムを紹介します。",
    },
    {
        "zh-TW": "字幕會蓋在任何全螢幕的簡報上面。",
        "en": "Subtitles are overlaid on top of any fullscreen presentation.",
        "ja": "字幕はどんな全画面プレゼンテーションの上にも表示されます。",
    },
    {
        "zh-TW": "觀眾也可以用手機選擇自己的語言。",
        "en": "The audience can also choose their own language on their phones.",
        "ja": "観客はスマートフォンで自分の言語を選ぶこともできます。",
    },
    {
        "zh-TW": "謝謝大家，接下來開放提問。",
        "en": "Thank you all, now let's open the floor for questions.",
        "ja": "皆さんありがとうございました。それでは質問を受け付けます。",
    },
]

CJK_LANGS = ("zh", "ja", "ko")


def is_cjk(lang: str) -> bool:
    return lang.split("-")[0] in CJK_LANGS


def tokenize(text: str, lang: str) -> list[str]:
    """CJK: one token per character. Others: words with their trailing space."""
    if is_cjk(lang):
        return list(text)
    words = text.split(" ")
    return [w + (" " if i < len(words) - 1 else "") for i, w in enumerate(words)]


class MockASR:
    name = "mock"

    def __init__(
        self,
        cjk_chars_per_s: float = 5.0,
        words_per_s: float = 2.5,
        gap_s: float = 0.8,
        loop: bool = True,
        **_: object,
    ):
        self.cjk_chars_per_s = cjk_chars_per_s
        self.words_per_s = words_per_s
        self.gap_s = gap_s
        self.loop = loop
        self._queue: asyncio.Queue[ASREvent | None] = asyncio.Queue()
        self._lang = "zh-TW"
        self._timeline: list[tuple[float, ASREvent]] = []
        self._cursor = 0
        self._audio_s = 0.0
        self._offset_s = 0.0

    async def start(self, source_lang: str, hints: list[str]) -> None:
        self._lang = source_lang if any(source_lang in s for s in SCRIPT) else "en"
        self._build_timeline()

    def _build_timeline(self) -> None:
        rate = self.cjk_chars_per_s if is_cjk(self._lang) else self.words_per_s
        t = self._offset_s
        timeline: list[tuple[float, ASREvent]] = []
        for item in SCRIPT:
            tokens = tokenize(item[self._lang], self._lang)
            start = t
            text = ""
            for tok in tokens:
                t += 1.0 / rate
                text += tok
                timeline.append((t, ASREvent("partial", text, start, t)))
            # Final arrives after a short "silence".
            timeline.append((t + 0.5, ASREvent("final", text, start, t)))
            t += self.gap_s
        self._timeline = timeline
        self._cursor = 0
        self._offset_s = t

    async def feed(self, pcm16: bytes) -> None:
        self._audio_s += len(pcm16) / BYTES_PER_SECOND
        while True:
            if self._cursor >= len(self._timeline):
                if not self.loop:
                    return
                self._build_timeline()
            at, event = self._timeline[self._cursor]
            if at > self._audio_s:
                return
            self._cursor += 1
            await self._queue.put(event)

    async def events(self) -> AsyncIterator[ASREvent]:
        while True:
            event = await self._queue.get()
            if event is None:
                return
            yield event

    async def stop(self) -> None:
        await self._queue.put(None)


class MockMT:
    name = "mock"

    def __init__(self, mt_delay_ms: float = 150, fail_langs: list[str] | None = None, **_: object):
        self.delay_s = mt_delay_ms / 1000
        self.fail_langs = set(fail_langs or [])
        self.calls: list[tuple[str, str, str]] = []

    async def translate(
        self, text: str, src: str, tgt: str, context: list[str], glossary: Glossary
    ) -> str:
        from core.engines.base import EngineError

        self.calls.append((text, src, tgt))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if tgt in self.fail_langs:
            raise EngineError(self.name, f"simulated failure for {tgt}")
        if src == tgt:
            return text
        for item in SCRIPT:
            full = item.get(src)
            if full and full.startswith(text) and tgt in item:
                target_tokens = tokenize(item[tgt], tgt)
                ratio = len(text) / len(full)
                n = max(1, round(len(target_tokens) * ratio))
                return "".join(target_tokens[:n]).rstrip()
        result = f"[{tgt}] {text}"
        for term, rendering in glossary.pairs(tgt):
            result = result.replace(term, rendering)
        return result
