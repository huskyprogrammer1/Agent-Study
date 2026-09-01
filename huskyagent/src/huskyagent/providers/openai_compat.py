"""OpenAI 兼容 API：DeepSeek、OpenRouter、百炼 DashScope、直连 OpenAI。"""

from __future__ import annotations

import os
from typing import Any, Iterator

from openai import OpenAI

from huskyagent.messages import Message, ToolCall, build_llm_payload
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


def merge_tool_call_delta(
    buckets: dict[int, dict[str, str]],
    index: int,
    *,
    call_id: str = "",
    name: str = "",
    arguments: str = "",
) -> None:
    """按 stream index 拼 tool_call 碎片。arguments 是 JSON 字符串片段，必须累加。"""
    slot = buckets.setdefault(index, {"id": "", "name": "", "arguments": ""})
    if call_id:
        slot["id"] = call_id
    if name:
        slot["name"] = name
    if arguments:
        slot["arguments"] += arguments


def finalized_tool_calls(buckets: dict[int, dict[str, str]]) -> tuple[ToolCall, ...]:
    return tuple(
        {"id": slot["id"], "name": slot["name"], "arguments": slot["arguments"]}
        for _, slot in sorted(buckets.items())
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

    def stream(
        self,
        messages: list[Message],
        system: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> Iterator[StreamEvent]:
        payload = build_llm_payload(system, messages)
        params: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "stream": True,
        }
        if tools:
            params["tools"] = tools
        try:
            stream = self.client.chat.completions.create(**params)
            chunks: list[str] = []
            buckets: dict[int, dict[str, str]] = {}
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta is None:
                    continue
                text = delta.content or ""
                if text:
                    chunks.append(text)
                    yield StreamEvent(type="text_delta", delta=text)
                for tool_call in getattr(delta, "tool_calls", None) or []:
                    function = tool_call.function
                    merge_tool_call_delta(
                        buckets,
                        tool_call.index,
                        call_id=tool_call.id or "",
                        name=(function.name or "") if function else "",
                        arguments=(function.arguments or "") if function else "",
                    )
            assembled = finalized_tool_calls(buckets)
            for call in assembled:
                yield StreamEvent(
                    type="tool_call",
                    tool_call_id=call["id"],
                    name=call["name"],
                    arguments=call["arguments"],
                )
            yield StreamEvent(type="done", content="".join(chunks), tool_calls=assembled)
        except Exception as exc:
            yield StreamEvent(type="error", error=str(exc))
