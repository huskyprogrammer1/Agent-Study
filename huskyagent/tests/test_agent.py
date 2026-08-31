"""mock Provider 测试，不消耗 API Key。"""

from __future__ import annotations

from huskyagent.agent import ChatAgent, DEFAULT_SYSTEM_PROMPT
from huskyagent.call_log import CallLog
from huskyagent.messages import assistant_message, build_llm_payload, user_message
from huskyagent.providers.base import StreamEvent
from huskyagent.providers.openai_compat import OpenAICompatProvider


class MockProvider:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, list]] = []
        self._index = 0

    def stream(self, messages, system):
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
    assert agent.context() == [{"role": "system", "content": DEFAULT_SYSTEM_PROMPT}]


def test_second_turn_includes_first_turn():
    provider = MockProvider(["第一轮回答", "第二轮回答"])
    agent = ChatAgent(provider)
    _drain(agent, "第一轮问题")
    _drain(agent, "第二轮问题")

    second_system, second_messages = provider.calls[1]
    assert second_system == DEFAULT_SYSTEM_PROMPT
    assert [m["role"] for m in second_messages] == ["user", "assistant", "user"]
    assert second_messages[0]["content"] == "第一轮问题"
    assert second_messages[1]["content"] == "第一轮回答"
    assert second_messages[2]["content"] == "第二轮问题"

    payload = agent.context()
    assert payload[0]["role"] == "system"
    assert [item["role"] for item in payload] == ["system", "user", "assistant", "user", "assistant"]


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
        def stream(self, messages, system):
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
