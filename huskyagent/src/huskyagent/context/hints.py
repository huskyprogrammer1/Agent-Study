"""Agent 状态栏。对齐 chapter5 SystemState 与 codex environment_context：动态信息用 user 消息贴在末尾。"""

from __future__ import annotations

import platform
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from huskyagent.messages import Message, user_message

HINT_OPEN = "<system_hint>"
HINT_CLOSE = "</system_hint>"


def wrap_hint(body: str) -> str:
    return f"{HINT_OPEN}\n{body}\n{HINT_CLOSE}"


def is_system_hint(content: str) -> bool:
    return content.lstrip().startswith(HINT_OPEN)


@dataclass
class SystemState:
    workdir: Path
    tool_call_counts: dict[str, int] = field(default_factory=dict)
    todos: list[dict[str, Any]] = field(default_factory=list)
    os_type: str = field(default_factory=platform.system)
    python_version: str = field(default_factory=lambda: f"Python {platform.python_version()}")
    warn_after: int = 3

    def __post_init__(self) -> None:
        self.workdir = Path(self.workdir).resolve()

    def record(self, tool_name: str) -> None:
        self.tool_call_counts[tool_name] = self.tool_call_counts.get(tool_name, 0) + 1

    def reset(self) -> None:
        self.tool_call_counts.clear()
        self.todos.clear()

    def render(self, now: datetime | None = None) -> str:
        current = now or datetime.now()
        parts = [
            "# System State",
            f"Current Time: {current.strftime('%Y-%m-%d %H:%M:%S')}",
            f"Working Directory: {self.workdir}",
            f"OS: {self.os_type}",
            f"Python: {self.python_version}",
        ]
        if self.tool_call_counts:
            parts.append("\n# Tool Call Statistics")
            for tool, count in sorted(self.tool_call_counts.items()):
                parts.append(f"- {tool}: {count} calls")
                if count >= self.warn_after:
                    parts.append(
                        f"  ⚠️  Tool '{tool}' has been called {count} times. "
                        "Consider alternative approaches."
                    )
        if self.todos:
            parts.append("\n# Current TODO List")
            icons = {"pending": "⬜", "in_progress": "🔄", "completed": "✅", "cancelled": "❌"}
            for todo in self.todos:
                status = todo.get("status", "pending")
                icon = icons.get(status, "⬜")
                todo_id = todo.get("id", "")
                content = todo.get("content", "")
                parts.append(f"{icon} [{todo_id}] {content} ({status})")
        return "\n".join(parts)


class SystemHints:
    def __init__(self, workdir: Path | str | SystemState) -> None:
        if isinstance(workdir, SystemState):
            self.state = workdir
        else:
            self.state = SystemState(workdir=Path(workdir))

    def attach(self, messages: list[Message], now: datetime | None = None) -> list[Message]:
        """复制 messages，在末尾追加本轮 hint。不修改入参。"""
        hint = user_message(wrap_hint(self.state.render(now=now)))
        return [*messages, hint]

    def reset(self) -> None:
        self.state.reset()
