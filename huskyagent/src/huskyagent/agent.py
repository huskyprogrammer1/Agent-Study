"""ReAct 循环：维护轨迹；每次 LLM 调用前 transform_context；工具前过钩子。"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from huskyagent.abort import AbortFlag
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
from huskyagent.sandbox.policy import AfterToolCall, BeforeToolCall, GateResult, default_before_tool_call
from huskyagent.tools.base import ToolResult
from huskyagent.tools.registry import ToolRegistry

DEFAULT_MAX_ITERATIONS = 20
ABORTED_ERROR = "Operation aborted"

BeforeToolCallHook = Callable[[BeforeToolCall], GateResult | None]
AfterToolCallHook = Callable[[AfterToolCall], ToolResult | None]
MessagesChangedHook = Callable[[list[Message]], None]


def counts_from_messages(messages: list[Message]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            name = call["name"]
            counts[name] = counts.get(name, 0) + 1
    return counts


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


def _aborted_result() -> ToolResult:
    return ToolResult(success=False, data={}, error=ABORTED_ERROR)


@dataclass
class _PreparedCall:
    call: ToolCall
    params: dict
    immediate: ToolResult | None = None
    sequential: bool = False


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
        before_tool_call: BeforeToolCallHook | None = default_before_tool_call,
        after_tool_call: AfterToolCallHook | None = None,
        tool_execution: Literal["parallel", "sequential"] = "parallel",
        on_messages_changed: MessagesChangedHook | None = None,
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
        self.before_tool_call = before_tool_call
        self.after_tool_call = after_tool_call
        self.tool_execution = tool_execution
        self.on_messages_changed = on_messages_changed
        self.session_label: str | None = None
        self._abort = AbortFlag()

    def abort(self) -> None:
        self._abort.abort()

    def transform_context(self, messages: list[Message] | None = None) -> list[Message]:
        """压缩旧 tool 结果（写回轨迹）后，在视图末尾注入本轮 system hint。"""
        source = self.messages if messages is None else messages
        compacted = self.compactor.maybe_compact(source)
        if compacted is not source:
            self.messages[:] = _canonical_messages(compacted)
            self._commit_messages()
        return self.hints.attach(self.messages)

    def context(self) -> list[dict]:
        """模型将看到的完整上下文：system + transform_context(messages)。"""
        return build_llm_payload(self.system_prompt, self.transform_context())

    def hint_text(self) -> str:
        return self.hints.attach([])[0]["content"]

    def status_text(self) -> str:
        tokens = self.compactor.estimate_tokens(self.messages)
        threshold = self.compactor.threshold
        turns = sum(1 for message in self.messages if message.get("role") == "user")
        lines = [
            f"workdir: {self.hints.state.workdir}",
            f"approx_tokens: {tokens} / {self.compactor.max_tokens} (trigger {threshold})",
            f"over_threshold: {tokens >= threshold}",
            f"turns: {turns}",
        ]
        if self.session_label is not None:
            lines.insert(0, f"session: {self.session_label}")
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
        self._commit_messages()
        yield from self._run_loop(max_iterations)

    def restore(self, messages: list[Message]) -> None:
        self.messages = _canonical_messages(messages)
        self._repair_unpaired_tools()
        self.hints.state.tool_call_counts = counts_from_messages(self.messages)
        self._abort.clear()
        self._commit_messages()

    def _commit_messages(self) -> None:
        if self.on_messages_changed is not None:
            self.on_messages_changed(_canonical_messages(self.messages))

    def _repair_unpaired_tools(self) -> None:
        have = {message.get("tool_call_id") for message in self.messages if message.get("role") == "tool"}
        for message in list(self.messages):
            if message.get("role") != "assistant":
                continue
            for call in message.get("tool_calls") or []:
                if call["id"] not in have:
                    self.messages.append(tool_message(call["id"], _result_text(_aborted_result())))
                    have.add(call["id"])

    def continue_turn(self, max_iterations: int | None = None) -> Iterator[StreamEvent]:
        if not self.messages:
            yield StreamEvent(type="error", error="No messages to continue from")
            return
        last = self.messages[-1]["role"]
        if last == "assistant":
            yield StreamEvent(type="error", error="Cannot continue from message role: assistant")
            return
        yield from self._run_loop(max_iterations)

    def _run_loop(self, max_iterations: int | None = None) -> Iterator[StreamEvent]:
        self._abort.clear()
        limit = self.max_iterations if max_iterations is None else max_iterations
        schemas = self.tools.openai_schemas() if self.tools is not None else None

        for _ in range(limit):
            if self._abort.aborted:
                yield StreamEvent(type="error", error="aborted")
                return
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
            try:
                for event in self.provider.stream(view, self.system_prompt, tools=schemas):
                    if self._abort.aborted:
                        had_error = True
                        error_text = "aborted"
                        break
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
            except KeyboardInterrupt:
                self._abort.abort()
                raise

            if self._abort.aborted and not had_error:
                had_error = True
                error_text = "aborted"
                yield StreamEvent(type="error", error="aborted")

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
            self._commit_messages()
            if not tool_calls:
                return

            try:
                yield from self._execute_tool_batch(tool_calls)
            except KeyboardInterrupt:
                self._abort.abort()
                self._fill_unpaired_tool_results(tool_calls)
                raise

            if self._abort.aborted:
                yield StreamEvent(type="error", error="aborted")
                return

        yield StreamEvent(type="error", error="max_iterations exceeded")

    def _prepare(self, call: ToolCall) -> _PreparedCall:
        if self._abort.aborted:
            return _PreparedCall(call=call, params={}, immediate=_aborted_result())

        params, parse_error = _parse_arguments(call["arguments"])
        if parse_error:
            return _PreparedCall(
                call=call,
                params={},
                immediate=ToolResult(success=False, data={}, error=parse_error),
            )
        if self.tools is None:
            return _PreparedCall(
                call=call,
                params=params,
                immediate=ToolResult(success=False, data={}, error="No tools registered"),
            )

        sequential = False
        tool = self.tools.get(call["name"])
        if tool is not None:
            sequential = tool.execution_mode == "sequential"

        if self.before_tool_call is not None:
            gate = self.before_tool_call(
                BeforeToolCall(
                    name=call["name"],
                    tool_call_id=call["id"],
                    arguments=params,
                    raw_arguments=call["arguments"],
                )
            )
            if self._abort.aborted:
                return _PreparedCall(call=call, params=params, immediate=_aborted_result(), sequential=sequential)
            if gate is not None and gate.block:
                reason = gate.reason or "Tool execution was blocked"
                return _PreparedCall(
                    call=call,
                    params=params,
                    immediate=ToolResult(success=False, data={}, error=reason),
                    sequential=sequential,
                )

        return _PreparedCall(call=call, params=params, sequential=sequential)

    def _execute_prepared(self, item: _PreparedCall) -> ToolResult:
        if item.immediate is not None:
            return item.immediate
        if self._abort.aborted:
            return _aborted_result()
        if self.tools is None:
            return ToolResult(success=False, data={}, error="No tools registered")
        return self.tools.execute(item.call["name"], item.params, abort=self._abort)

    def _run_prepared(self, prepared: list[_PreparedCall]) -> list[ToolResult]:
        results: list[ToolResult | None] = [None] * len(prepared)
        pending: list[int] = []
        for index, item in enumerate(prepared):
            if item.immediate is not None:
                results[index] = item.immediate
            else:
                pending.append(index)

        sequential = self.tool_execution == "sequential" or any(
            prepared[index].sequential for index in pending
        )
        if sequential or len(pending) <= 1:
            for index in pending:
                results[index] = self._execute_prepared(prepared[index])
        else:
            with ThreadPoolExecutor(max_workers=min(8, len(pending))) as pool:
                futures = {pool.submit(self._execute_prepared, prepared[index]): index for index in pending}
                try:
                    for future in as_completed(futures):
                        index = futures[future]
                        try:
                            results[index] = future.result()
                        except Exception as exc:
                            results[index] = ToolResult(success=False, data={}, error=str(exc))
                except KeyboardInterrupt:
                    self._abort.abort()
                    raise

        return [result if result is not None else _aborted_result() for result in results]

    def _apply_after(self, item: _PreparedCall, result: ToolResult) -> ToolResult:
        if self.after_tool_call is None:
            return result
        override = self.after_tool_call(
            AfterToolCall(
                name=item.call["name"],
                tool_call_id=item.call["id"],
                arguments=item.params,
                result=result,
            )
        )
        return override if override is not None else result

    def _commit_result(self, call: ToolCall, result: ToolResult) -> ToolResult:
        self.hints.state.record(call["name"])
        self.messages.append(tool_message(call["id"], _result_text(result)))
        self._commit_messages()
        return result

    def _fill_unpaired_tool_results(self, tool_calls: list[ToolCall]) -> None:
        have = {message.get("tool_call_id") for message in self.messages if message.get("role") == "tool"}
        for call in tool_calls:
            if call["id"] not in have:
                self._commit_result(call, _aborted_result())

    def _execute_tool_batch(self, tool_calls: list[ToolCall]) -> Iterator[StreamEvent]:
        prepared: list[_PreparedCall] = []
        results: list[ToolResult] | None = None
        try:
            for call in tool_calls:
                yield StreamEvent(
                    type="tool_execution_start",
                    tool_call_id=call["id"],
                    name=call["name"],
                    arguments=call["arguments"],
                )
                prepared.append(self._prepare(call))
            results = self._run_prepared(prepared)
        except KeyboardInterrupt:
            self._abort.abort()
            self._commit_available(prepared, results)
            self._fill_unpaired_tool_results(tool_calls)
            raise

        for call, item, result in zip(tool_calls, prepared, results, strict=True):
            finalized = self._apply_after(item, result)
            self._commit_result(call, finalized)
            yield StreamEvent(
                type="tool_execution_complete",
                tool_call_id=call["id"],
                name=call["name"],
                content=_brief_result(finalized),
                error=finalized.error or "",
            )

    def _commit_available(
        self,
        prepared: list[_PreparedCall],
        results: list[ToolResult] | None,
    ) -> None:
        have = {message.get("tool_call_id") for message in self.messages if message.get("role") == "tool"}
        if results is None:
            return
        for item, result in zip(prepared, results):
            if item.call["id"] in have:
                continue
            finalized = self._apply_after(item, result)
            self._commit_result(item.call, finalized)

    def reset(self) -> None:
        self.messages.clear()
        self.hints.reset()
        self._abort.clear()
        self._commit_messages()


ChatAgent = Agent
