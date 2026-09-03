"""精确字符串替换。找不到或不唯一时失败；不做正则。"""

from __future__ import annotations

from typing import Any

from huskyagent.tools.base import BaseTool
from huskyagent.tools.write import python_syntax_check


class EditTool(BaseTool):
    name = "edit"
    execution_mode = "sequential"
    description = (
        "Replace exact text in an existing file. You must read the file first. "
        "old_string must match exactly, including whitespace. If it appears more "
        "than once, the call fails unless replace_all is true. Do not use bash "
        "sed/awk for edits."
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "File path. Relative paths are resolved against the working directory.",
            },
            "old_string": {
                "type": "string",
                "description": "Exact text to find. Must be unique in the file unless replace_all is true.",
            },
            "new_string": {
                "type": "string",
                "description": "Replacement text.",
            },
            "replace_all": {
                "type": "boolean",
                "description": "If true, replace every occurrence of old_string. Default false.",
            },
        },
        "required": ["path", "old_string", "new_string"],
        "additionalProperties": False,
    }

    def _execute_impl(self, params: dict[str, Any], abort=None) -> dict[str, Any]:
        file_path = self.resolve_path(params["path"])
        old_string = params["old_string"]
        new_string = params["new_string"]
        replace_all = bool(params.get("replace_all", False))

        if not isinstance(old_string, str) or not isinstance(new_string, str):
            return {"error": "old_string and new_string must be strings"}
        if old_string == "":
            return {"error": "old_string cannot be empty"}
        if not file_path.exists():
            return {"error": f"File not found: {file_path}"}
        if not file_path.is_file():
            return {"error": f"Not a file: {file_path}"}

        content = file_path.read_text(encoding="utf-8")
        if old_string not in content:
            preview = old_string if len(old_string) <= 100 else old_string[:100] + "..."
            return {"error": f"String not found in file: {preview}"}

        occurrences = content.count(old_string)
        if not replace_all and occurrences > 1:
            return {
                "error": (
                    f"String appears {occurrences} times in file. "
                    "Use replace_all=true or provide more context to make it unique."
                )
            }

        if replace_all:
            new_content = content.replace(old_string, new_string)
            replacements = occurrences
        else:
            new_content = content.replace(old_string, new_string, 1)
            replacements = 1

        file_path.write_text(new_content, encoding="utf-8")
        result: dict[str, Any] = {
            "path": str(file_path),
            "replacements": replacements,
            "old_length": len(content),
            "new_length": len(new_content),
        }
        syntax = python_syntax_check(file_path, new_content)
        if syntax is not None:
            result["syntax_check"] = syntax
        return result
