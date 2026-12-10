"""Ollama (local LLM) MT adapter."""

from __future__ import annotations

import re

import httpx

from core.engines.base import EngineError
from core.engines.http import post_json
from core.models import Glossary

LANG_NAMES = {
    "zh-TW": "Traditional Chinese (Taiwan)",
    "zh-CN": "Simplified Chinese",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
}
_QUOTES = {'"': '"', "'": "'", "「": "」", "『": "』", "“": "”"}
_THINK = re.compile(r"<think>.*?</think>", re.S)


def build_messages(text: str, src: str, tgt: str, context: list[str], glossary: Glossary) -> list[dict]:
    src_name, tgt_name = LANG_NAMES.get(src, src), LANG_NAMES.get(tgt, tgt)
    rules = [
        f"You are a live interpreter translating a spoken talk from {src_name} into {tgt_name}.",
        "Output only the translation of the current sentence: no quotes, notes, romanization or explanations.",
        "Keep it natural and conversational, as subtitles. Keep the meaning; do not add content.",
        "The sentence may be cut off mid-way; translate only what is there.",
    ]
    terms = glossary.pairs(tgt)
    if terms:
        rules.append("Always use these term translations: " + "; ".join(f"{s} = {t}" for s, t in terms))
    user = ""
    if context:
        user += "Previous sentences (for context only, do not translate):\n" + "\n".join(context) + "\n\n"
    user += f"Current sentence:\n{text}"
    return [{"role": "system", "content": "\n".join(rules)}, {"role": "user", "content": user}]


def clean_output(text: str) -> str:
    text = _THINK.sub("", text).strip()
    if text.lower().startswith(("translation:", "譯文：")):
        text = text.split(":", 1)[-1].split("：", 1)[-1].strip()
    if len(text) >= 2 and _QUOTES.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


class OllamaMT:
    name = "ollama"

    def __init__(
        self,
        model: str = "qwen3:8b",
        host: str = "http://127.0.0.1:11434",
        timeout_s: float = 10.0,
        retries: int = 1,
        keep_alive: str = "30m",
        temperature: float = 0.2,
        client: httpx.AsyncClient | None = None,
        **_: object,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.timeout_s = timeout_s
        self.retries = retries
        self.keep_alive = keep_alive
        self.temperature = temperature
        self._client = client or httpx.AsyncClient()

    async def warmup(self) -> None:
        """Load the model into memory and fail early if Ollama or the model is missing."""
        try:
            r = await self._client.get(f"{self.host}/api/tags", timeout=3)
        except httpx.HTTPError as exc:
            raise EngineError(self.name, f"Ollama is not running at {self.host} ({exc.__class__.__name__})") from exc
        names = {m.get("name") for m in r.json().get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise EngineError(self.name, f"model {self.model} not pulled (run: ollama pull {self.model})")
        # A real-sized request with a long timeout: the first load may read GBs from disk,
        # and the first full generation finishes GPU setup before speech starts.
        await post_json(
            self._client, self.name, f"{self.host}/api/chat",
            json=self._payload(build_messages("大家好，歡迎來到今天的演講。", "zh-TW", "en", [], Glossary())),
            timeout_s=180, retries=0,
        )  # fmt: skip

    def _payload(self, messages: list[dict]) -> dict:
        return {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": self.keep_alive,
            "options": {"temperature": self.temperature, "num_predict": 256},
        }

    async def translate(self, text: str, src: str, tgt: str, context: list[str], glossary: Glossary) -> str:
        data = await post_json(
            self._client, self.name, f"{self.host}/api/chat",
            json=self._payload(build_messages(text, src, tgt, context, glossary)),
            timeout_s=self.timeout_s, retries=self.retries,
        )  # fmt: skip
        out = clean_output(data.get("message", {}).get("content", ""))
        if not out:
            raise EngineError(self.name, "empty translation")
        return out

    async def aclose(self) -> None:
        await self._client.aclose()
