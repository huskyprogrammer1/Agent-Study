"""取消后补齐 tool 配对；continue_turn 不加新 user。"""

from __future__ import annotations

import threading
import time

from huskyagent.abort import AbortFlag
from huskyagent.agent import Agent
from huskyagent.providers.base import StreamEvent
from huskyagent.tools.base import BaseTool
from huskyagent.tools.registry import ToolRegistry


class ScriptedToolProvider:
    def __init__(self, rounds: list[tuple[str, list]]) -> None:
        self.rounds = rounds
        self.calls: list[tuple] = []
        self._index = 0

    def stream(self, messages, system, tools=None):
        self.calls.append((system, [dict(m) for m in messages], tools))
        text, tool_calls = self.rounds[self._index]
        self._index += 1
        yield StreamEvent(type="done", content=text, tool_calls=tuple(tool_calls))


class FlakyProvider:
    def __init__(self) -> None:
        self.calls = 0

    def stream(self, messages, system, tools=None):
        self.calls += 1
        if self.calls == 1:
            yield StreamEvent(type="error", error="boom")
            return
        yield StreamEvent(type="text_delta", delta="ok")
        yield StreamEvent(type="done", content="ok")


class SlowTool(BaseTool):
    name = "read"
    execution_mode = "parallel"
    description = "sleep"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "additionalProperties": True}

    def __init__(self, workdir, delay: float, started: threading.Event) -> None:
        super().__init__(workdir)
        self.delay = delay
        self.started = started

    def _execute_impl(self, params, abort: AbortFlag | None = None) -> dict:
        self.started.set()
        deadline = time.monotonic() + self.delay
        while time.monotonic() < deadline:
            if abort is not None and abort.aborted:
                return {"error": "Operation aborted"}
            time.sleep(0.02)
        return {"path": params.get("path", ""), "ok": True}


def test_abort_fills_missing_tool_results(tmp_path):
    started = threading.Event()
    slow = SlowTool(tmp_path, delay=2.0, started=started)
    provider = ScriptedToolProvider(
        [
            (
                "",
                [
                    {"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'},
                    {"id": "c2", "name": "read", "arguments": '{"path": "b.txt"}'},
                ],
            ),
            ("should-not-run", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path, tools=[slow]))

    def killer() -> None:
        started.wait(timeout=2)
        agent.abort()

    thread = threading.Thread(target=killer)
    thread.start()
    events = list(agent.chat("read both"))
    thread.join(timeout=2)

    tool_messages = [m for m in agent.messages if m["role"] == "tool"]
    assistant = next(m for m in agent.messages if m["role"] == "assistant")
    assert len(tool_messages) == len(assistant["tool_calls"])
    assert {m["tool_call_id"] for m in tool_messages} == {"c1", "c2"}
    assert all("aborted" in m["content"].lower() for m in tool_messages)
    assert any(event.type == "error" and event.error == "aborted" for event in events)
    assert provider._index == 1
    _ = agent.status_text()


def test_continue_does_not_append_user():
    provider = FlakyProvider()
    agent = Agent(provider)
    list(agent.chat("hello"))
    assert [m["role"] for m in agent.messages] == ["user"]
    list(agent.continue_turn())
    assert [m["role"] for m in agent.messages] == ["user", "assistant"]
    assert agent.messages[0]["content"] == "hello"
    assert agent.messages[1]["content"] == "ok"
    assert provider.calls == 2


def test_continue_rejects_assistant_tail():
    class Once:
        def stream(self, messages, system, tools=None):
            yield StreamEvent(type="done", content="bye")

    agent = Agent(Once())
    list(agent.chat("hi"))
    events = list(agent.continue_turn())
    assert any(event.type == "error" and "assistant" in event.error for event in events)
    assert [m["role"] for m in agent.messages] == ["user", "assistant"]


def test_continue_rejects_empty():
    class Unused:
        def stream(self, messages, system, tools=None):
            yield StreamEvent(type="done", content="x")

    agent = Agent(Unused())
    events = list(agent.continue_turn())
    assert any(event.type == "error" and "No messages" in event.error for event in events)
