"""LLM Provider 抽象。`agent.py` 只依赖本接口，不直接 import openai。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator, Literal, Protocol

from huskyagent.messages import Message, ToolCall


@dataclass(frozen=True)
class StreamEvent:
    type: Literal[
        "text_delta",
        "tool_call",
        "tool_execution_start",
        "tool_execution_complete",
        "done",
        "error",
    ]
    delta: str = ""
    content: str = ""
    error: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str = ""
    name: str = ""
    arguments: str = ""


class LLMProvider(Protocol):
    def stream(
        self,
        messages: list[Message],
        system: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> Iterator[StreamEvent]:
        """yield text_delta / tool_call / done / error。tools 为 OpenAI function schema。"""
        ...
