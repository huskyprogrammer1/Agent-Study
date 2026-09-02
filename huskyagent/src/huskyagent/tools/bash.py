"""一次性 subprocess 执行命令。无持久 session、无后台 job。"""

from __future__ import annotations

import subprocess
from typing import Any

from huskyagent.context.truncate import truncate_tail
from huskyagent.tools.base import BaseTool

DEFAULT_TIMEOUT_SEC = 30


class BashTool(BaseTool):
    name = "bash"
    description = (
        "Run a shell command in the working directory and return stdout, stderr, "
        "and exit_code. Use this to run tests or scripts. Do not use bash to read "
        "or edit files (use read/edit instead). Do not use cat, sed, or awk as a "
        "substitute for those tools."
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Shell command to run. Executed with the workspace as cwd.",
            },
            "timeout_sec": {
                "type": "number",
                "description": f"Timeout in seconds. Default {DEFAULT_TIMEOUT_SEC}.",
            },
        },
        "required": ["command"],
        "additionalProperties": False,
    }

    def _execute_impl(self, params: dict[str, Any]) -> dict[str, Any]:
        command = params["command"]
        if not isinstance(command, str) or not command.strip():
            return {"error": "command must be a non-empty string"}

        timeout = params.get("timeout_sec")
        if timeout is None or timeout <= 0:
            timeout = DEFAULT_TIMEOUT_SEC
        else:
            timeout = float(timeout)

        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=self.workdir,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "error": f"Command timed out after {timeout}s",
                "command": command,
            }

        stdout = truncate_tail(completed.stdout)
        stderr = truncate_tail(completed.stderr)
        result: dict[str, Any] = {
            "command": command,
            "exit_code": completed.returncode,
            "stdout": stdout.text,
            "stderr": stderr.text,
        }
        if stdout.truncated or stderr.truncated:
            result["truncated"] = True
        if completed.returncode != 0:
            result["error"] = f"Command exited with code {completed.returncode}"
        return result
