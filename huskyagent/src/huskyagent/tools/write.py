"""覆盖写入文本文件；自动创建父目录。不跑全量 linter，仅对 .py 做 ast 语法检查。"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from huskyagent.tools.base import BaseTool


class WriteTool(BaseTool):
    name = "write"
    execution_mode = "sequential"
    description = (
        "Write (overwrite) a text file in the workspace. Creates parent directories. "
        "Use this to create a new file or replace a file entirely. Prefer edit for "
        "small changes to an existing file. Do not use bash redirection to write files."
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path. Relative paths are resolved against the working directory.",
            },
            "content": {
                "type": "string",
                "description": "Full file contents to write. Overwrites the file if it already exists.",
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    }

    def _execute_impl(self, params: dict[str, Any], abort=None) -> dict[str, Any]:
        file_path = self.resolve_path(params["path"])
        content = params["content"]
        if not isinstance(content, str):
            return {"error": "content must be a string"}

        if file_path.exists() and file_path.is_dir():
            return {"error": f"Path is a directory: {file_path}"}

        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding="utf-8")

        result: dict[str, Any] = {
            "path": str(file_path),
            "bytes_written": len(content.encode("utf-8")),
            "lines_written": len(content.split("\n")),
        }
        syntax = python_syntax_check(file_path, content)
        if syntax is not None:
            result["syntax_check"] = syntax
        return result


def python_syntax_check(file_path: Path, content: str) -> dict[str, Any] | None:
    if file_path.suffix != ".py":
        return None
    try:
        ast.parse(content, filename=str(file_path))
    except SyntaxError as exc:
        return {"language": "python", "has_errors": True, "errors": str(exc)}
    return {"language": "python", "has_errors": False}
