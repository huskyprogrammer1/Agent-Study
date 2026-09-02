"""System Hint 注入：hint 在 view 里，不进 self.messages。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from huskyagent.agent import Agent, DEFAULT_SYSTEM_PROMPT
from huskyagent.context.hints import SystemHints, SystemState, is_system_hint
from huskyagent.providers.base import StreamEvent
from huskyagent.tools.registry import ToolRegistry


class MockProvider:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, list]] = []
        self._index = 0

    def stream(self, messages, system, tools=None):
        self.calls.append((system, [dict(m) for m in messages]))
        text = self.replies[self._index]
        self._index += 1
        yield StreamEvent(type="text_delta", delta=text)
        yield StreamEvent(type="done", content=text)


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


def _drain(agent: Agent, text: str) -> None:
    list(agent.chat(text))


def test_render_contains_env_and_counts(tmp_path: Path) -> None:
    state = SystemState(workdir=tmp_path)
    state.record("read")
    state.record("read")
    state.record("read")
    body = state.render(now=datetime(2026, 9, 1, 18, 32, 0))
    assert "Current Time: 2026-09-01 18:32:00" in body
    assert str(tmp_path.resolve()) in body
    assert "OS:" in body
    assert "- read: 3 calls" in body
    assert "has been called 3 times" in body


def test_attach_does_not_mutate_input(tmp_path: Path) -> None:
    hints = SystemHints(tmp_path)
    original = [{"role": "user", "content": "hi", "timestamp": "t"}]
    view = hints.attach(original)
    assert len(original) == 1
    assert is_system_hint(view[-1]["content"])


def test_hint_not_stored_in_messages() -> None:
    provider = MockProvider(["ok"])
    agent = Agent(provider)
    _drain(agent, "hello")
    assert [m["role"] for m in agent.messages] == ["user", "assistant"]
    assert all(not is_system_hint(m.get("content") or "") for m in agent.messages)
    sent = provider.calls[0][1]
    assert is_system_hint(sent[-1]["content"])


def test_system_prompt_unchanged_across_turns() -> None:
    provider = MockProvider(["a", "b"])
    agent = Agent(provider)
    _drain(agent, "one")
    _drain(agent, "two")
    assert provider.calls[0][0] == DEFAULT_SYSTEM_PROMPT
    assert provider.calls[1][0] == DEFAULT_SYSTEM_PROMPT
    assert provider.calls[0][0] == provider.calls[1][0]


def test_tool_counter_increments_on_failure(tmp_path: Path) -> None:
    provider = ScriptedToolProvider(
        [
            ("", [{"id": "c1", "name": "read", "arguments": '{"path": "missing.txt"}'}]),
            ("sorry", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path))
    _drain(agent, "read missing")
    assert agent.hints.state.tool_call_counts["read"] == 1
    assert all(not is_system_hint(m.get("content") or "") for m in agent.messages)
    hint = provider.calls[1][1][-1]["content"]
    assert "- read: 1 calls" in hint


def test_hint_text_and_status(tmp_path: Path) -> None:
    agent = Agent(MockProvider(["ok"]), tools=ToolRegistry(tmp_path))
    _drain(agent, "hi")
    assert is_system_hint(agent.hint_text())
    status = agent.status_text()
    assert str(tmp_path.resolve()) in status
    assert "approx_tokens:" in status
    assert "tools: (none yet)" in status


class AlwaysToolProvider:
    def stream(self, messages, system, tools=None):
        yield StreamEvent(
            type="done",
            content="",
            tool_calls=(
                {"id": "c", "name": "read", "arguments": '{"path": "nope.txt"}'},
            ),
        )


def test_twenty_tool_rounds_do_not_crash(tmp_path: Path) -> None:
    agent = Agent(AlwaysToolProvider(), tools=ToolRegistry(tmp_path), max_iterations=20)
    events = list(agent.chat("loop"))
    assert any(event.type == "error" and "max_iterations" in event.error for event in events)
    assert agent.hints.state.tool_call_counts["read"] == 20
    assert all(not is_system_hint(m.get("content") or "") for m in agent.messages)
