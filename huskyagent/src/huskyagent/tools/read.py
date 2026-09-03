"""读取工作目录中的文本文件。不处理图片 / PDF / notebook。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from huskyagent.context.truncate import truncate_head
from huskyagent.tools.base import BaseTool

DEFAULT_LIMIT = 2000
MAX_LINE_CHARS = 2000


class ReadTool(BaseTool):
    name = "read"
    description = (
        "Read a text file from the workspace. Use this when you need file contents. "
        "Paths may be relative to the working directory. Do not use this for images, "
        "PDFs, or binaries — those return an error. For large files, pass offset "
        "(1-based line number) and limit. Results include line numbers. "
        "A missing file returns an error; it is OK to try."
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path. Relative paths are resolved against the working directory.",
            },
            "offset": {
                "type": "integer",
                "description": "1-based line number to start reading from. Omit to start at line 1.",
            },
            "limit": {
                "type": "integer",
                "description": f"Maximum number of lines to return. Default {DEFAULT_LIMIT}. Negative means read to the end.",
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    }

    def _execute_impl(self, params: dict[str, Any], abort=None) -> dict[str, Any]:
        file_path = self.resolve_path(params["path"])
        if not file_path.exists():
            return {"error": f"File not found: {file_path}"}
        if not file_path.is_file():
            return {"error": f"Not a file: {file_path}"}

        offset = params.get("offset")
        start = 1 if offset is None else int(offset)
        if start < 1:
            start = 1

        raw_limit = params.get("limit")
        limit = DEFAULT_LIMIT if raw_limit is None else int(raw_limit)

        return _read_text(file_path, start=start, limit=limit)


def _read_text(file_path: Path, start: int, limit: int) -> dict[str, Any]:
    with file_path.open("rb") as fh:
        sample = fh.read(8192)
    if b"\x00" in sample:
        return {"error": "File appears to be binary. Cannot read as text."}

    try:
        text = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return {"error": "File appears to be binary. Cannot read as text."}

    lines = text.splitlines()
    total = len(lines)
    idx = start - 1
    selected = lines[idx:] if limit < 0 else lines[idx : idx + limit]

    formatted: list[str] = []
    for i, line in enumerate(selected, start=start):
        content = line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + "... (line truncated)"
        formatted.append(f"{i}|{content}")

    end_line = start + len(selected) - 1 if selected else start - 1
    content = "\n".join(formatted)
    truncated = truncate_head(content)
    result: dict[str, Any] = {
        "path": str(file_path),
        "total_lines": total,
        "start_line": start if selected else None,
        "end_line": end_line if selected else None,
        "content": truncated.text,
    }
    if truncated.truncated:
        result["truncated"] = True
        result["original_chars"] = truncated.original_chars
        result["original_lines"] = truncated.original_lines
    return result
