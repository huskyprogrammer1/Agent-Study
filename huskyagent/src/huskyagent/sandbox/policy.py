"""路径 jail 与 bash 黑名单。

黑名单挡常见误操作，不宣称安全：`$(echo rm) -rf /` 仍能绕过。
完整隔离要对标 OS 沙箱（Seatbelt / bubblewrap），不在本阶段。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class PathEscapeError(ValueError):
    """解析后的路径不在工作目录内。"""


@dataclass
class BeforeToolCall:
    name: str
    tool_call_id: str
    arguments: dict[str, Any]
    raw_arguments: str


@dataclass
class AfterToolCall:
    name: str
    tool_call_id: str
    arguments: dict[str, Any]
    result: Any


@dataclass
class GateResult:
    block: bool = False
    reason: str = ""


def assert_in_workdir(path: Path, workdir: Path) -> Path:
    """resolve 后必须位于 workdir 之下（含 workdir 本身）。跟随符号链接。"""
    resolved = path.expanduser().resolve()
    root = workdir.expanduser().resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PathEscapeError(f"Path escapes working directory: {resolved}") from exc
    return resolved


def _normalize_for_match(command: str) -> str:
    return " ".join(command.lower().split())


# 匹配用规范化后的小写字符串。以下绕过是预期的，不是漏测：
#   $(echo rm) -rf /
#   find / -exec rm {} \;
_DENY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+/\s*(\*|$)"),
        "Dangerous command blocked: rm -rf /",
    ),
    (
        re.compile(r"\brm\s+-[a-z]*f[a-z]*r[a-z]*\s+/\s*(\*|$)"),
        "Dangerous command blocked: rm -rf /",
    ),
    (re.compile(r"\bmkfs(\.\w+)?\b"), "Dangerous command blocked: mkfs"),
    (re.compile(r"\bdd\b.*\bif=/dev/"), "Dangerous command blocked: dd if=/dev/"),
    (
        re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;?\s*:"),
        "Dangerous command blocked: fork bomb",
    ),
    (
        re.compile(r"\b(shutdown|reboot|halt|poweroff)\b"),
        "Dangerous command blocked: shutdown/reboot",
    ),
    (
        re.compile(r"\b(curl|wget)\b.*\|\s*(ba)?sh\b"),
        "Dangerous command blocked: pipe to shell",
    ),
)

_CONFIRM_RM = re.compile(r"\brm\b")


def assess_bash(command: str) -> GateResult:
    """命中 deny → block=True。回传原因给模型；command 原文不在这里改写。"""
    text = _normalize_for_match(command)
    if not text:
        return GateResult(block=False)
    for pattern, reason in _DENY_PATTERNS:
        if pattern.search(text):
            return GateResult(block=True, reason=reason)
    return GateResult(block=False)


def needs_confirm(command: str) -> bool:
    """必拒之外、仍想人工看一眼的命令（本阶段：rm）。"""
    if assess_bash(command).block:
        return False
    return bool(_CONFIRM_RM.search(_normalize_for_match(command)))


def default_before_tool_call(
    ctx: BeforeToolCall,
    *,
    confirm: Callable[[str], bool] | None = None,
) -> GateResult:
    if ctx.name != "bash":
        return GateResult(block=False)
    command = str(ctx.arguments.get("command", ""))
    denied = assess_bash(command)
    if denied.block:
        return denied
    if needs_confirm(command):
        if confirm is None or not confirm(command):
            return GateResult(
                block=True,
                reason="Command requires confirmation but was not approved",
            )
    return GateResult(block=False)
