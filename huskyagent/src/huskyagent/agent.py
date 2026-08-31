"""最小对话循环：维护轨迹，每轮只调用一次 LLM，不处理 tool_calls。"""

from __future__ import annotations

from typing import Iterator

from huskyagent.call_log import CallLog
from huskyagent.messages import Message, assistant_message, build_llm_payload, user_message
from huskyagent.providers.base import LLMProvider, StreamEvent

DEFAULT_SYSTEM_PROMPT = "你是 HuskyAgent，一个正在从零构建的对话 Agent。先专注回答问题，暂不调用工具。"


class ChatAgent:
    def __init__(
        self,
        provider: LLMProvider,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        call_log: CallLog | None = None,
    ) -> None:
        self.provider = provider
        self.system_prompt = system_prompt
        self.call_log = call_log
        self.messages: list[Message] = []
        self.last_call_id: int | None = None

    def context(self) -> list[dict[str, str]]:
        """当前发给模型的完整上下文：system_prompt + messages（chapter1.md §2.1）。"""
        return build_llm_payload(self.system_prompt, self.messages)

    def chat(self, user_input: str) -> Iterator[StreamEvent]:
        self.messages.append(user_message(user_input))
        request_body = {
            "model": getattr(self.provider, "model", None),
            "messages": self.context(),
        }
        call_id = self.call_log.record_request(request_body) if self.call_log else None
        self.last_call_id = call_id

        full_content = ""
        had_error = False
        error_text = ""
        for event in self.provider.stream(self.messages, self.system_prompt):
            if event.type == "text_delta":
                full_content += event.delta
            elif event.type == "done" and event.content:
                full_content = event.content
            elif event.type == "error":
                had_error = True
                error_text = event.error
            yield event

        if not had_error:
            self.messages.append(assistant_message(full_content))
        if self.call_log and call_id is not None:
            if had_error:
                self.call_log.record_response(call_id, {"error": error_text})
            else:
                self.call_log.record_response(
                    call_id,
                    {
                        "message": {"role": "assistant", "content": full_content},
                        "streamed": True,
                    },
                )

    def reset(self) -> None:
        self.messages.clear()
