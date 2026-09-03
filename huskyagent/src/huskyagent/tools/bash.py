"""一次性 subprocess 执行命令。无持久 session、无后台 job。

deny 列表的权威在 before_tool_call；本工具不重复检查，以免两套规则漂移。
cwd=workdir 不是路径 jail：`cat ~/.ssh/id_rsa` 仍然能读。
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import Any

from huskyagent.abort import AbortFlag
from huskyagent.context.truncate import truncate_tail
from huskyagent.tools.base import BaseTool

DEFAULT_TIMEOUT_SEC = 30
_POLL_SEC = 0.1


def _kill_process(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if proc.pid and hasattr(os, "killpg"):
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
        else:
            proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            if proc.pid and hasattr(os, "killpg"):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
            else:
                proc.kill()
    except OSError:
        pass


class BashTool(BaseTool):
    name = "bash"
    execution_mode = "sequential"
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

    def _execute_impl(
        self,
        params: dict[str, Any],
        abort: AbortFlag | None = None,
    ) -> dict[str, Any]:
        command = params["command"]
        if not isinstance(command, str) or not command.strip():
            return {"error": "command must be a non-empty string"}

        timeout = params.get("timeout_sec")
        if timeout is None or timeout <= 0:
            timeout = DEFAULT_TIMEOUT_SEC
        else:
            timeout = float(timeout)

        if abort is not None and abort.aborted:
            return {"error": "Operation aborted", "command": command}

        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=self.workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        deadline = time.monotonic() + timeout
        stdout = ""
        stderr = ""
        try:
            while True:
                if abort is not None and abort.aborted:
                    _kill_process(proc)
                    stdout, stderr = _drain(proc)
                    return {
                        "error": "Operation aborted",
                        "command": command,
                        "stdout": truncate_tail(stdout).text,
                        "stderr": truncate_tail(stderr).text,
                    }
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _kill_process(proc)
                    stdout, stderr = _drain(proc)
                    return {
                        "error": f"Command timed out after {timeout}s",
                        "command": command,
                        "stdout": truncate_tail(stdout).text,
                        "stderr": truncate_tail(stderr).text,
                    }
                try:
                    stdout, stderr = proc.communicate(timeout=min(_POLL_SEC, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                _kill_process(proc)

        out = truncate_tail(stdout)
        err = truncate_tail(stderr)
        result: dict[str, Any] = {
            "command": command,
            "exit_code": proc.returncode if proc.returncode is not None else -1,
            "stdout": out.text,
            "stderr": err.text,
        }
        if out.truncated or err.truncated:
            result["truncated"] = True
        if proc.returncode not in (0, None):
            result["error"] = f"Command exited with code {proc.returncode}"
        return result


def _drain(proc: subprocess.Popen) -> tuple[str, str]:
    try:
        stdout, stderr = proc.communicate(timeout=1)
        return stdout or "", stderr or ""
    except subprocess.TimeoutExpired:
        _kill_process(proc)
        try:
            stdout, stderr = proc.communicate(timeout=1)
            return stdout or "", stderr or ""
        except Exception:
            return "", ""
    except Exception:
        return "", ""
