"""窗口化压缩：只改旧 tool.content，保留 user 与 tool_call_id。"""

from huskyagent.context.compaction import COMPRESSED_PREFIX, WindowedCompactor
from huskyagent.messages import assistant_message, tool_message, user_message


def _long_tool(call_id: str, size: int = 4000) -> dict:
    return tool_message(call_id, "P" * size)


def test_below_threshold_returns_same_list() -> None:
    messages = [user_message("goal"), assistant_message("ok")]
    compactor = WindowedCompactor(max_tokens=32_000)
    assert compactor.maybe_compact(messages) is messages


def test_windowed_keeps_recent_tool_results() -> None:
    messages = [
        user_message("fix the bug"),
        assistant_message("read", tool_calls=[{"id": "c1", "name": "read", "arguments": '{"path": "a.py"}'}]),
        _long_tool("c1"),
        assistant_message("read more", tool_calls=[{"id": "c2", "name": "read", "arguments": '{"path": "b.py"}'}]),
        _long_tool("c2"),
        assistant_message("read again", tool_calls=[{"id": "c3", "name": "read", "arguments": '{"path": "c.py"}'}]),
        _long_tool("c3"),
        assistant_message("bash", tool_calls=[{"id": "c4", "name": "bash", "arguments": '{"command": "ls"}'}]),
        tool_message("c4", "ok"),
    ]
    compactor = WindowedCompactor(max_tokens=200, trigger_ratio=0.8, keep_recent_tool_results=2)
    assert compactor.should_compact(messages)
    compacted = compactor.maybe_compact(messages)
    assert compacted is not messages
    assert compacted[0]["content"] == "fix the bug"
    assert compacted[1]["tool_calls"][0]["id"] == "c1"
    assert compacted[2]["tool_call_id"] == "c1"
    assert compacted[2]["content"].startswith(COMPRESSED_PREFIX)
    assert compacted[4]["tool_call_id"] == "c2"
    assert compacted[4]["content"].startswith(COMPRESSED_PREFIX)
    assert compacted[6]["content"] == "P" * 4000
    assert compacted[8]["content"] == "ok"


def test_compaction_does_not_drop_user_goal() -> None:
    messages = [user_message("keep this goal"), _long_tool("c1"), _long_tool("c2")]
    compacted = WindowedCompactor(max_tokens=50, keep_recent_tool_results=1).maybe_compact(messages)
    assert compacted[0]["role"] == "user"
    assert compacted[0]["content"] == "keep this goal"


def test_already_compressed_is_not_compressed_again() -> None:
    messages = [
        user_message("goal"),
        tool_message("c1", f"{COMPRESSED_PREFIX}\nalready"),
        _long_tool("c2"),
        _long_tool("c3"),
    ]
    compacted = WindowedCompactor(max_tokens=50, keep_recent_tool_results=1).maybe_compact(messages)
    assert compacted[1]["content"] == f"{COMPRESSED_PREFIX}\nalready"


def test_custom_summarizer() -> None:
    messages = [user_message("goal"), _long_tool("old"), tool_message("new", "recent")]
    compactor = WindowedCompactor(
        max_tokens=50,
        keep_recent_tool_results=1,
        summarizer=lambda _text: "path=a.py exit=0",
    )
    compacted = compactor.maybe_compact(messages)
    assert compacted[1]["content"].startswith(COMPRESSED_PREFIX)
    assert "path=a.py" in compacted[1]["content"]
    assert compacted[2]["content"] == "recent"


def test_agent_transform_persists_compaction_without_storing_hint(tmp_path) -> None:
    from huskyagent.agent import Agent
    from huskyagent.context.hints import is_system_hint
    from huskyagent.providers.base import StreamEvent
    from huskyagent.tools.registry import ToolRegistry

    class Dummy:
        def stream(self, messages, system, tools=None):
            yield StreamEvent(type="done", content="ok")

    agent = Agent(
        Dummy(),
        tools=ToolRegistry(tmp_path),
        compactor=WindowedCompactor(max_tokens=50, keep_recent_tool_results=1),
    )
    agent.messages = [
        user_message("goal"),
        assistant_message("t", tool_calls=[{"id": "c1", "name": "read", "arguments": "{}"}]),
        _long_tool("c1"),
        assistant_message("t", tool_calls=[{"id": "c2", "name": "read", "arguments": "{}"}]),
        tool_message("c2", "recent"),
    ]
    view = agent.transform_context()
    assert agent.messages[2]["content"].startswith(COMPRESSED_PREFIX)
    assert agent.messages[4]["content"] == "recent"
    assert is_system_hint(view[-1]["content"])
    assert not is_system_hint(agent.messages[-1].get("content") or "")
