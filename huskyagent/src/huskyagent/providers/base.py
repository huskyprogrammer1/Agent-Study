"""LLM Provider 抽象。`agent.py` 只依赖本接口，不直接 import openai。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Literal, Protocol

from huskyagent.messages import Message


@dataclass(frozen=True)
class StreamEvent:
    type: Literal["text_delta", "done", "error"]
    delta: str = ""
    content: str = ""
    error: str = ""


class LLMProvider(Protocol):
    def stream(
        self,
        messages: list[Message],
        system: str,
    ) -> Iterator[StreamEvent]:
        """yield text_delta / done / error。调用方传入完整轨迹，由 Provider 拼上 system。"""
        ...
