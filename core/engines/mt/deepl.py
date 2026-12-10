"""DeepL MT adapter (cloud). Key from the OS keychain: ``core.tools.set_key deepl``."""

from __future__ import annotations

import httpx

from core.engines.base import EngineError
from core.engines.http import post_json
from core.models import Glossary
from core.secrets import get_key

SOURCE = {"zh-TW": "ZH", "zh-CN": "ZH", "zh": "ZH", "en": "EN", "ja": "JA", "ko": "KO"}
TARGET = {"zh-TW": "ZH-HANT", "zh-CN": "ZH-HANS", "en": "EN-US", "ja": "JA", "ko": "KO"}


class DeepLMT:
    name = "deepl"

    def __init__(
        self,
        timeout_s: float = 4.0,
        retries: int = 1,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
        **_: object,
    ):
        self.timeout_s = timeout_s
        self.retries = retries
        self._key = api_key
        self._client = client or httpx.AsyncClient()

    def _api_key(self) -> str:
        key = self._key or get_key(self.name)
        if not key:
            raise EngineError(self.name, "no API key (run: uv run python -m core.tools.set_key deepl)")
        return key

    def _url(self, key: str) -> str:
        host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
        return f"https://{host}/v2/translate"

    async def warmup(self) -> None:
        self._api_key()

    async def translate(self, text: str, src: str, tgt: str, context: list[str], glossary: Glossary) -> str:
        key = self._api_key()
        payload = {
            "text": [text],
            "source_lang": SOURCE.get(src, src.upper()),
            "target_lang": TARGET.get(tgt, tgt.upper()),
        }
        if context:
            payload["context"] = "\n".join(context)
        data = await post_json(
            self._client, self.name, self._url(key),
            json=payload, headers={"Authorization": f"DeepL-Auth-Key {key}"},
            timeout_s=self.timeout_s, retries=self.retries,
        )  # fmt: skip
        try:
            out = data["translations"][0]["text"]
        except (KeyError, IndexError) as exc:
            raise EngineError(self.name, "unexpected response shape") from exc
        # DeepL glossaries need server-side setup (M2); meanwhile replace terms after translation.
        for term, rendering in glossary.pairs(tgt):
            out = out.replace(term, rendering)
        return out

    async def aclose(self) -> None:
        await self._client.aclose()
