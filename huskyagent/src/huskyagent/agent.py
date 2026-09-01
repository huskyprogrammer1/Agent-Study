"""ReAct 循环：维护轨迹；有 tool_calls 则串行执行再继续调 LLM。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from huskyagent.call_log import CallLog
from huskyagent.messages import (
    Message,
    ToolCall,
    assistant_message,
    build_llm_payload,
    tool_message,
    user_message,
)
from huskyagent.providers.base import LLMProvider, StreamEvent
from huskyagent.tools.base import ToolResult
from huskyagent.tools.registry import ToolRegistry

DEFAULT_MAX_ITERATIONS = 20


def load_system_prompt() -> str:
    path = Path(__file__).parent / "system_prompt.md"
    return path.read_text(encoding="utf-8")


DEFAULT_SYSTEM_PROMPT = load_system_prompt()


def _parse_arguments(raw: str) -> tuple[dict, str | None]:
    if not raw or not raw.strip():
        return {}, None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, f"Invalid JSON arguments: {exc}"
    if not isinstance(parsed, dict):
        return {}, "Tool arguments must be a JSON object"
    return parsed, None


def _result_text(result: ToolResult) -> str:
    return json.dumps(result.to_payload(), ensure_ascii=False)


def _brief_result(result: ToolResult) -> str:
    if result.error:
        text = result.error
    elif "path" in result.data:
        text = str(result.data["path"])
    elif "exit_code" in result.data:
        text = f"exit {result.data['exit_code']}"
    else:
        text = json.dumps(result.data, ensure_ascii=False)
    if len(text) > 160:
        return text[:160] + "..."
    return text


class Agent:
    def __init__(
        self,
        provider: LLMProvider,
        system_prompt: str | None = None,
        tools: ToolRegistry | None = None,
        call_log: CallLog | None = None,
        workdir: Path | str | None = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ) -> None:
        self.provider = provider
        self.system_prompt = DEFAULT_SYSTEM_PROMPT if system_prompt is None else system_prompt
        if tools is not None:
            self.tools = tools
        elif workdir is not None:
            self.tools = ToolRegistry(workdir)
        else:
            self.tools = None
        self.call_log = call_log
        self.messages: list[Message] = []
        self.last_call_id: int | None = None
        self.max_iterations = max_iterations

    def context(self) -> list[dict]:
        """当前发给模型的完整上下文：system_prompt + messages。"""
        return build_llm_payload(self.system_prompt, self.messages)

    def chat(self, user_input: str, max_iterations: int | None = None) -> Iterator[StreamEvent]:
        self.messages.append(user_message(user_input))
        limit = self.max_iterations if max_iterations is None else max_iterations
        schemas = self.tools.openai_schemas() if self.tools is not None else None

        for _ in range(limit):
            request_body = {
                "model": getattr(self.provider, "model", None),
                "messages": self.context(),
            }
            if schemas:
                request_body["tools"] = schemas
            call_id = self.call_log.record_request(request_body) if self.call_log else None
            self.last_call_id = call_id

            full_content = ""
            tool_calls: list[ToolCall] = []
            had_error = False
            error_text = ""
            for event in self.provider.stream(self.messages, self.system_prompt, tools=schemas):
                if event.type == "text_delta":
                    full_content += event.delta
                elif event.type == "done":
                    if event.content:
                        full_content = event.content
                    tool_calls = list(event.tool_calls)
                elif event.type == "error":
                    had_error = True
                    error_text = event.error
                yield event

            if self.call_log and call_id is not None:
                if had_error:
                    self.call_log.record_response(call_id, {"error": error_text})
                else:
                    self.call_log.record_response(
                        call_id,
                        {
                            "message": {
                                "role": "assistant",
                                "content": full_content,
                                "tool_calls": tool_calls,
                            },
                            "streamed": True,
                        },
                    )

            if had_error:
                return

            self.messages.append(assistant_message(full_content, tool_calls=tool_calls or None))
            if not tool_calls:
                return

            for call in tool_calls:
                yield StreamEvent(
                    type="tool_execution_start",
                    tool_call_id=call["id"],
                    name=call["name"],
                    arguments=call["arguments"],
                )
                params, parse_error = _parse_arguments(call["arguments"])
                if parse_error:
                    result = ToolResult(success=False, data={}, error=parse_error)
                elif self.tools is None:
                    result = ToolResult(success=False, data={}, error="No tools registered")
                else:
                    result = self.tools.execute(call["name"], params)
                self.messages.append(tool_message(call["id"], _result_text(result)))
                yield StreamEvent(
                    type="tool_execution_complete",
                    tool_call_id=call["id"],
                    name=call["name"],
                    content=_brief_result(result),
                    error=result.error or "",
                )

        yield StreamEvent(type="error", error="max_iterations exceeded")

    def reset(self) -> None:
        self.messages.clear()


ChatAgent = Agent
