"""mock Provider 测试，不消耗 API Key。"""

from __future__ import annotations

from huskyagent.agent import Agent, ChatAgent, DEFAULT_SYSTEM_PROMPT
from huskyagent.call_log import CallLog
from huskyagent.context import is_system_hint
from huskyagent.messages import (
    assistant_message,
    build_llm_payload,
    tool_message,
    user_message,
)
from huskyagent.providers.base import StreamEvent
from huskyagent.providers.openai_compat import OpenAICompatProvider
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


def _drain(agent: ChatAgent, text: str) -> None:
    list(agent.chat(text))


def test_build_llm_payload_matches_section_2_1():
    payload = build_llm_payload(
        "你是 HuskyAgent...",
        [
            user_message("第一轮问题"),
            assistant_message("第一轮回答"),
            user_message("第二轮问题"),
        ],
    )
    assert payload[0] == {"role": "system", "content": "你是 HuskyAgent..."}
    assert [item["role"] for item in payload] == ["system", "user", "assistant", "user"]
    assert [item["content"] for item in payload] == [
        "你是 HuskyAgent...",
        "第一轮问题",
        "第一轮回答",
        "第二轮问题",
    ]
    assert all("timestamp" not in item for item in payload)


def test_messages_append_order():
    agent = ChatAgent(MockProvider(["你好", "记得"]), DEFAULT_SYSTEM_PROMPT)
    _drain(agent, "第一轮问题")
    _drain(agent, "第二轮问题")
    assert [m["role"] for m in agent.messages] == ["user", "assistant", "user", "assistant"]
    assert agent.messages[0]["content"] == "第一轮问题"
    assert agent.messages[1]["content"] == "你好"
    assert agent.messages[2]["content"] == "第二轮问题"
    assert agent.messages[3]["content"] == "记得"


def test_reset_clears_history():
    agent = ChatAgent(MockProvider(["ok"]))
    _drain(agent, "记住这个")
    assert agent.messages
    agent.reset()
    assert agent.messages == []
    payload = agent.context()
    assert payload[0] == {"role": "system", "content": DEFAULT_SYSTEM_PROMPT}
    assert payload[-1]["role"] == "user"
    assert is_system_hint(payload[-1]["content"])
    assert agent.hints.state.tool_call_counts == {}


def test_second_turn_includes_first_turn():
    provider = MockProvider(["第一轮回答", "第二轮回答"])
    agent = ChatAgent(provider)
    _drain(agent, "第一轮问题")
    _drain(agent, "第二轮问题")

    second_system, second_messages = provider.calls[1]
    assert second_system == DEFAULT_SYSTEM_PROMPT
    assert [m["role"] for m in second_messages] == ["user", "assistant", "user", "user"]
    assert second_messages[0]["content"] == "第一轮问题"
    assert second_messages[1]["content"] == "第一轮回答"
    assert second_messages[2]["content"] == "第二轮问题"
    assert is_system_hint(second_messages[3]["content"])

    payload = agent.context()
    assert payload[0]["role"] == "system"
    assert [item["role"] for item in payload] == [
        "system",
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
    ]
    assert is_system_hint(payload[-1]["content"])


def test_from_env_uses_deepseek_key(monkeypatch):
    for name in (
        "OPENROUTER_API_KEY",
        "DASHSCOPE_API_KEY",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "DEEPSEEK_BASE_URL",
        "DEFAULT_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    provider = OpenAICompatProvider.from_env()
    assert provider.model == "deepseek-v4-flash"
    assert "api.deepseek.com" in str(provider.client.base_url)


def test_error_does_not_append_assistant():
    class ErrorProvider:
        def stream(self, messages, system, tools=None):
            yield StreamEvent(type="error", error="boom")

    agent = ChatAgent(ErrorProvider())
    events = list(agent.chat("hello"))
    assert events[0].type == "error"
    assert [m["role"] for m in agent.messages] == ["user"]


def test_call_log_records_request_and_response(tmp_path):
    log = CallLog(tmp_path)
    agent = ChatAgent(MockProvider(["你好"]), call_log=log)
    list(agent.chat("hi"))
    data = log.path.read_text(encoding="utf8")
    assert '"type": "model_request"' in data
    assert '"type": "model_response"' in data
    assert '"content": "hi"' in data
    assert '"content": "你好"' in data
    assert agent.last_call_id == 1


def test_build_llm_payload_includes_tool_calls():
    payload = build_llm_payload(
        "sys",
        [
            user_message("read it"),
            assistant_message(
                "ok",
                tool_calls=[{"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'}],
            ),
            tool_message("c1", '{"success": true}'),
        ],
    )
    assert payload[0] == {"role": "system", "content": "sys"}
    assert payload[1]["role"] == "user"
    assert payload[2]["tool_calls"] == [
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "read", "arguments": '{"path": "a.txt"}'},
        }
    ]
    assert payload[3] == {"role": "tool", "tool_call_id": "c1", "content": '{"success": true}'}
    assert all("timestamp" not in item for item in payload)


class ScriptedToolProvider:
    def __init__(self, rounds: list[tuple[str, list]]) -> None:
        self.rounds = rounds
        self.calls: list[tuple] = []
        self._index = 0

    def stream(self, messages, system, tools=None):
        self.calls.append((system, [dict(m) for m in messages], tools))
        text, tool_calls = self.rounds[self._index]
        self._index += 1
        if text:
            yield StreamEvent(type="text_delta", delta=text)
        yield StreamEvent(type="done", content=text, tool_calls=tuple(tool_calls))


def test_tool_loop_appends_tool_messages(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    provider = ScriptedToolProvider(
        [
            (
                "reading",
                [{"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'}],
            ),
            ("done", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path))
    events = list(agent.chat("read a.txt"))
    assert [m["role"] for m in agent.messages] == ["user", "assistant", "tool", "assistant"]
    assert agent.messages[1]["tool_calls"][0]["name"] == "read"
    assert agent.messages[2]["tool_call_id"] == "c1"
    assert "hello" in agent.messages[2]["content"]
    assert agent.messages[3]["content"] == "done"
    types = [event.type for event in events]
    assert "tool_execution_start" in types
    assert "tool_execution_complete" in types
    second_messages = provider.calls[1][1]
    assert [m["role"] for m in second_messages] == ["user", "assistant", "tool", "user"]
    assert is_system_hint(second_messages[-1]["content"])


def test_tool_error_is_appended_not_raised(tmp_path):
    provider = ScriptedToolProvider(
        [
            (
                "",
                [{"id": "c1", "name": "read", "arguments": '{"path": "missing.txt"}'}],
            ),
            ("sorry", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path))
    list(agent.chat("read missing"))
    assert [m["role"] for m in agent.messages] == ["user", "assistant", "tool", "assistant"]
    assert "not found" in agent.messages[2]["content"].lower()
    assert agent.messages[3]["content"] == "sorry"


def test_invalid_tool_arguments_are_returned(tmp_path):
    provider = ScriptedToolProvider(
        [
            ("", [{"id": "c1", "name": "read", "arguments": "{not json"}]),
            ("fixed", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path))
    list(agent.chat("read"))
    assert "Invalid JSON" in agent.messages[2]["content"]
    assert agent.messages[3]["content"] == "fixed"


def test_max_iterations_stops(tmp_path):
    provider = ScriptedToolProvider(
        [
            ("", [{"id": f"c{i}", "name": "read", "arguments": '{"path": "nope.txt"}'}])
            for i in range(5)
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path), max_iterations=3)
    events = list(agent.chat("loop"))
    assert any(event.type == "error" and "max_iterations" in event.error for event in events)
    assert provider._index == 3
    roles = [m["role"] for m in agent.messages]
    assert roles[0] == "user"
    assert roles.count("assistant") == 3
    assert roles.count("tool") == 3


def test_blocked_bash_keeps_tool_pairing(tmp_path):
    provider = ScriptedToolProvider(
        [
            ("", [{"id": "c1", "name": "bash", "arguments": '{"command": "rm -rf scratch_to_delete"}'}]),
            ("nope", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path))
    list(agent.chat("danger"))
    assert agent.messages[1]["tool_calls"][0]["id"] == "c1"
    assert agent.messages[2]["tool_call_id"] == "c1"
