"""工具基类。Agent 只通过 ToolResult 看成败，失败也要变成可回传的 error。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from huskyagent.abort import AbortFlag
from huskyagent.sandbox.policy import assert_in_workdir


@dataclass
class ToolResult:
    success: bool
    data: dict[str, Any]
    error: str | None = None

    def to_payload(self) -> dict[str, Any]:
        """给模型看的结构化结果：data + success，失败时带 error。"""
        payload = dict(self.data)
        payload["success"] = self.success
        if self.error:
            payload["error"] = self.error
        return payload


class BaseTool(ABC):
    name: str
    description: str
    parameters: dict[str, Any]
    execution_mode: Literal["parallel", "sequential"] = "parallel"

    def __init__(self, workdir: Path | str) -> None:
        self.workdir = Path(workdir).expanduser().resolve()

    def resolve_path(self, path: str) -> Path:
        raw = Path(path).expanduser()
        if not raw.is_absolute():
            raw = self.workdir / raw
        return assert_in_workdir(raw, self.workdir)

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def execute(self, params: dict[str, Any], abort: AbortFlag | None = None) -> ToolResult:
        try:
            data = self._execute_impl(params, abort)
        except Exception as exc:
            return ToolResult(success=False, data={}, error=str(exc))
        error = data.get("error")
        if error:
            return ToolResult(success=False, data=data, error=str(error))
        return ToolResult(success=True, data=data)

    @abstractmethod
    def _execute_impl(
        self,
        params: dict[str, Any],
        abort: AbortFlag | None = None,
    ) -> dict[str, Any]:
        """成功返回业务字段；可预期失败返回 {"error": "..."}。"""
        ...
