"""ReAct 循环：维护轨迹；每次 LLM 调用前 transform_context（压缩 + 状态栏）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator

from huskyagent.call_log import CallLog
from huskyagent.context.compaction import WindowedCompactor
from huskyagent.context.hints import SystemHints, is_system_hint
from huskyagent.context.truncate import DEFAULT_MAX_CHARS, truncate_head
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
    raw = json.dumps(result.to_payload(), ensure_ascii=False)
    return truncate_head(raw, max_chars=DEFAULT_MAX_CHARS).text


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


def _canonical_messages(messages: list[Message]) -> list[Message]:
    return [message for message in messages if not is_system_hint(message.get("content") or "")]


class Agent:
    def __init__(
        self,
        provider: LLMProvider,
        system_prompt: str | None = None,
        tools: ToolRegistry | None = None,
        call_log: CallLog | None = None,
        workdir: Path | str | None = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
        hints: SystemHints | None = None,
        compactor: WindowedCompactor | None = None,
    ) -> None:
        self.provider = provider
        self.system_prompt = DEFAULT_SYSTEM_PROMPT if system_prompt is None else system_prompt
        if tools is not None:
            self.tools = tools
        elif workdir is not None:
            self.tools = ToolRegistry(workdir)
        else:
            self.tools = None
        if workdir is not None:
            resolved_workdir = Path(workdir)
        elif self.tools is not None:
            resolved_workdir = self.tools.workdir
        else:
            resolved_workdir = Path.cwd()
        self.hints = hints if hints is not None else SystemHints(resolved_workdir)
        self.compactor = compactor if compactor is not None else WindowedCompactor()
        self.call_log = call_log
        self.messages: list[Message] = []
        self.last_call_id: int | None = None
        self.max_iterations = max_iterations

    def transform_context(self, messages: list[Message] | None = None) -> list[Message]:
        """压缩旧 tool 结果（写回轨迹）后，在视图末尾注入本轮 system hint。"""
        source = self.messages if messages is None else messages
        compacted = self.compactor.maybe_compact(source)
        if compacted is not source:
            self.messages[:] = _canonical_messages(compacted)
        return self.hints.attach(self.messages)

    def context(self) -> list[dict]:
        """模型将看到的完整上下文：system + transform_context(messages)。"""
        return build_llm_payload(self.system_prompt, self.transform_context())

    def hint_text(self) -> str:
        return self.hints.attach([])[0]["content"]

    def status_text(self) -> str:
        tokens = self.compactor.estimate_tokens(self.messages)
        threshold = self.compactor.threshold
        lines = [
            f"workdir: {self.hints.state.workdir}",
            f"approx_tokens: {tokens} / {self.compactor.max_tokens} (trigger {threshold})",
            f"over_threshold: {tokens >= threshold}",
        ]
        counts = self.hints.state.tool_call_counts
        if counts:
            lines.append("tools:")
            for name, count in sorted(counts.items()):
                lines.append(f"  {name}: {count}")
        else:
            lines.append("tools: (none yet)")
        return "\n".join(lines)

    def chat(self, user_input: str, max_iterations: int | None = None) -> Iterator[StreamEvent]:
        self.messages.append(user_message(user_input))
        limit = self.max_iterations if max_iterations is None else max_iterations
        schemas = self.tools.openai_schemas() if self.tools is not None else None

        for _ in range(limit):
            view = self.transform_context()
            request_body = {
                "model": getattr(self.provider, "model", None),
                "messages": build_llm_payload(self.system_prompt, view),
            }
            if schemas:
                request_body["tools"] = schemas
            call_id = self.call_log.record_request(request_body) if self.call_log else None
            self.last_call_id = call_id

            full_content = ""
            tool_calls: list[ToolCall] = []
            had_error = False
            error_text = ""
            for event in self.provider.stream(view, self.system_prompt, tools=schemas):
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
                self.hints.state.record(call["name"])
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
        self.hints.reset()


ChatAgent = Agent
