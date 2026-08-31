"""OpenAI 兼容 API：DeepSeek、OpenRouter、百炼 DashScope、直连 OpenAI。"""

from __future__ import annotations

import os
from typing import Iterator

from openai import OpenAI

from huskyagent.messages import Message, build_llm_payload
from huskyagent.providers.base import StreamEvent

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

# (env key, default base_url, default model)
_PROVIDERS: tuple[tuple[str, str | None, str], ...] = (
    ("OPENROUTER_API_KEY", OPENROUTER_BASE_URL, "openai/gpt-4o-mini"),
    ("DEEPSEEK_API_KEY", DEEPSEEK_BASE_URL, "deepseek-v4-flash"),
    ("DASHSCOPE_API_KEY", DASHSCOPE_BASE_URL, "qwen-plus"),
    ("OPENAI_API_KEY", None, "gpt-4o-mini"),
)


class OpenAICompatProvider:
    def __init__(self, api_key: str, model: str, base_url: str | None = None) -> None:
        self.model = model
        self.client = OpenAI(api_key=api_key, base_url=base_url)

    @classmethod
    def from_env(cls, model: str | None = None) -> OpenAICompatProvider:
        explicit_base = os.getenv("OPENAI_BASE_URL")
        env_model = os.getenv("DEFAULT_MODEL")

        for key_name, default_base, default_model in _PROVIDERS:
            key = os.getenv(key_name)
            if not key:
                continue
            if key_name == "DEEPSEEK_API_KEY":
                default_base = os.getenv("DEEPSEEK_BASE_URL") or default_base
            return cls(
                api_key=key,
                model=model or env_model or default_model,
                base_url=explicit_base or default_base,
            )
        raise RuntimeError(
            "未找到 API Key。请在 .env 中设置 DEEPSEEK_API_KEY、OPENAI_API_KEY、"
            "OPENROUTER_API_KEY 或 DASHSCOPE_API_KEY。"
        )

    def stream(self, messages: list[Message], system: str) -> Iterator[StreamEvent]:
        payload = build_llm_payload(system, messages)
        try:
            stream = self.client.chat.completions.create(
                model=self.model,
                messages=payload,  # type: ignore[arg-type]
                stream=True,
            )
            chunks: list[str] = []
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content or ""
                if delta:
                    chunks.append(delta)
                    yield StreamEvent(type="text_delta", delta=delta)
            yield StreamEvent(type="done", content="".join(chunks))
        except Exception as exc:
            yield StreamEvent(type="error", error=str(exc))
