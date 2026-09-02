"""窗口化压缩。对齐 pi estimateTokens(chars/4) + 实验 2-10 windowed：只改旧 tool.content。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from huskyagent.messages import Message, ToolMessage

COMPRESSED_PREFIX = "[COMPRESSED]"

Summarizer = Callable[[str], str]


def estimate_tokens(messages: list[Message]) -> int:
    """廉价估计，对齐 pi：字符数 / 4。"""
    total = 0
    for message in messages:
        total += len(message.get("content") or "")
        for call in message.get("tool_calls") or []:
            total += len(call.get("name") or "") + len(call.get("arguments") or "")
    return total // 4


def is_compressed(content: str) -> bool:
    return content.lstrip().startswith(COMPRESSED_PREFIX)


def heuristic_compress(content: str, keep_chars: int = 500) -> str:
    if is_compressed(content):
        return content
    n = len(content)
    if n <= keep_chars * 2:
        return f"{COMPRESSED_PREFIX}\n{content}"
    head = content[:keep_chars]
    tail = content[-keep_chars:]
    return f"{COMPRESSED_PREFIX}\n{head}\n...\n{tail}\n(original {n} chars)"


@dataclass
class WindowedCompactor:
    max_tokens: int = 32_000
    trigger_ratio: float = 0.8
    keep_recent_tool_results: int = 4
    keep_chars: int = 500
    summarizer: Summarizer | None = None

    @property
    def threshold(self) -> int:
        return int(self.max_tokens * self.trigger_ratio)

    def estimate_tokens(self, messages: list[Message]) -> int:
        return estimate_tokens(messages)

    def should_compact(self, messages: list[Message]) -> bool:
        return self.estimate_tokens(messages) >= self.threshold

    def maybe_compact(self, messages: list[Message]) -> list[Message]:
        """超阈值则返回新 list（旧 tool.content 被替换）；否则返回原 list。"""
        if not self.should_compact(messages):
            return messages

        tool_indices = [i for i, message in enumerate(messages) if message["role"] == "tool"]
        keep = set(tool_indices[-self.keep_recent_tool_results :]) if self.keep_recent_tool_results else set()

        changed = False
        result: list[Message] = []
        for index, message in enumerate(messages):
            if message["role"] != "tool" or index in keep:
                result.append(message)
                continue
            content = message.get("content") or ""
            if is_compressed(content):
                result.append(message)
                continue
            compressed = self._compress_one(content)
            updated: ToolMessage = {
                "role": "tool",
                "tool_call_id": message["tool_call_id"],
                "content": compressed,
                "timestamp": message["timestamp"],
            }
            result.append(updated)
            changed = True
        return result if changed else messages

    def _compress_one(self, content: str) -> str:
        if self.summarizer is not None:
            summary = self.summarizer(content).strip()
            if not summary.startswith(COMPRESSED_PREFIX):
                summary = f"{COMPRESSED_PREFIX}\n{summary}"
            return summary
        return heuristic_compress(content, keep_chars=self.keep_chars)
