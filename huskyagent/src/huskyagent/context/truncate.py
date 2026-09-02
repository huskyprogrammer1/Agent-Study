"""工具输出截断。语义对齐 pi harness/utils/truncate.ts：行数与字符数双限制，先到先停。"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_MAX_CHARS = 30_000
DEFAULT_MAX_LINES = 2_000


@dataclass(frozen=True)
class TruncationResult:
    text: str
    truncated: bool
    original_chars: int
    original_lines: int
    truncated_by: str | None = None


def _split_lines(text: str) -> list[str]:
    if text == "":
        return []
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def _notice(original_chars: int, original_lines: int, shown_chars: int, shown_lines: int, kind: str) -> str:
    return (
        f"\n... (truncated {kind}: original {original_chars} chars / {original_lines} lines; "
        f"showing {shown_chars} chars / {shown_lines} lines)"
    )


def truncate_head(
    text: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
) -> TruncationResult:
    """保留开头。适合 read。"""
    return _truncate(text, max_chars=max_chars, max_lines=max_lines, from_tail=False)


def truncate_tail(
    text: str,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_lines: int = DEFAULT_MAX_LINES,
) -> TruncationResult:
    """保留结尾。适合 bash（错误通常在最后）。"""
    return _truncate(text, max_chars=max_chars, max_lines=max_lines, from_tail=True)


def _truncate(text: str, max_chars: int, max_lines: int, from_tail: bool) -> TruncationResult:
    lines = _split_lines(text)
    original_chars = len(text)
    original_lines = len(lines)
    if original_chars <= max_chars and original_lines <= max_lines:
        return TruncationResult(
            text=text,
            truncated=False,
            original_chars=original_chars,
            original_lines=original_lines,
        )

    selected: list[str] = []
    used_chars = 0
    truncated_by = "lines"
    sequence = reversed(lines) if from_tail else iter(lines)

    for line in sequence:
        extra = len(line) + (1 if selected else 0)
        if len(selected) >= max_lines:
            truncated_by = "lines"
            break
        if used_chars + extra > max_chars:
            truncated_by = "chars"
            if not selected:
                selected.append(line[-max_chars:] if from_tail else line[:max_chars])
                used_chars = len(selected[0])
            break
        selected.append(line)
        used_chars += extra

    if from_tail:
        selected.reverse()

    body = "\n".join(selected)
    kind = "tail" if from_tail else "head"
    text_out = body + _notice(original_chars, original_lines, len(body), len(selected), kind)
    return TruncationResult(
        text=text_out,
        truncated=True,
        original_chars=original_chars,
        original_lines=original_lines,
        truncated_by=truncated_by,
    )
