"""Phase 1 消息类型与上下文组装。

对应 chapter1.md §2.1：

    上下文 = system_prompt（静态前缀） + messages[]（动态轨迹）

每次调用 LLM 时，由 `build_llm_payload` 拼出发给模型的完整 payload。
`timestamp` 只存在于内部轨迹，不发给模型，为 Phase 3 System Hint 预留。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, TypedDict


class UserMessage(TypedDict):
    role: Literal["user"]
    content: str
    timestamp: str


class AssistantMessage(TypedDict):
    role: Literal["assistant"]
    content: str
    timestamp: str


Message = UserMessage | AssistantMessage


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def user_message(content: str) -> UserMessage:
    return {"role": "user", "content": content, "timestamp": _now()}


def assistant_message(content: str) -> AssistantMessage:
    return {"role": "assistant", "content": content, "timestamp": _now()}


def build_llm_payload(system_prompt: str, messages: list[Message]) -> list[dict[str, str]]:
    """组装 §2.1 的 LLM payload：system（静态）在前，轨迹消息在后。"""
    payload: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    payload.extend({"role": message["role"], "content": message["content"]} for message in messages)
    return payload
