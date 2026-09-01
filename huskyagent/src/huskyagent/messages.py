"""消息类型与上下文组装。

上下文 = system_prompt（静态前缀） + messages[]（动态轨迹）。
Phase 2 轨迹可含 assistant.tool_calls 与 role=tool；timestamp 不发给模型。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, TypedDict


class UserMessage(TypedDict):
    role: Literal["user"]
    content: str
    timestamp: str


class ToolCall(TypedDict):
    id: str
    name: str
    arguments: str


class AssistantMessageRequired(TypedDict):
    role: Literal["assistant"]
    content: str
    timestamp: str


class AssistantMessage(AssistantMessageRequired, total=False):
    tool_calls: list[ToolCall]


class ToolMessage(TypedDict):
    role: Literal["tool"]
    tool_call_id: str
    content: str
    timestamp: str


Message = UserMessage | AssistantMessage | ToolMessage


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def user_message(content: str) -> UserMessage:
    return {"role": "user", "content": content, "timestamp": _now()}


def assistant_message(
    content: str,
    tool_calls: list[ToolCall] | None = None,
) -> AssistantMessage:
    message: AssistantMessage = {"role": "assistant", "content": content, "timestamp": _now()}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def tool_message(tool_call_id: str, content: str) -> ToolMessage:
    return {
        "role": "tool",
        "tool_call_id": tool_call_id,
        "content": content,
        "timestamp": _now(),
    }


def build_llm_payload(system_prompt: str, messages: list[Message]) -> list[dict[str, Any]]:
    """组装发给模型的 payload：system 在前；不含 timestamp。"""
    payload: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for message in messages:
        role = message["role"]
        if role == "tool":
            payload.append(
                {
                    "role": "tool",
                    "tool_call_id": message["tool_call_id"],
                    "content": message["content"],
                }
            )
        elif role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
            tool_calls = message.get("tool_calls") or []
            if tool_calls:
                item["tool_calls"] = [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {"name": call["name"], "arguments": call["arguments"]},
                    }
                    for call in tool_calls
                ]
            payload.append(item)
        else:
            payload.append({"role": "user", "content": message["content"]})
    return payload
