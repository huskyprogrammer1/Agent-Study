"""名字 → 工具实例。Agent 只依赖本模块，不直接 import 各个工具类。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from huskyagent.abort import AbortFlag
from huskyagent.tools.base import BaseTool, ToolResult
from huskyagent.tools.bash import BashTool
from huskyagent.tools.edit import EditTool
from huskyagent.tools.read import ReadTool
from huskyagent.tools.write import WriteTool


def default_tools(workdir: Path) -> list[BaseTool]:
    return [
        ReadTool(workdir),
        WriteTool(workdir),
        EditTool(workdir),
        BashTool(workdir),
    ]


class ToolRegistry:
    def __init__(
        self,
        workdir: Path | str | None = None,
        tools: list[BaseTool] | None = None,
    ) -> None:
        self.workdir = Path(workdir) if workdir is not None else Path.cwd()
        registered = tools if tools is not None else default_tools(self.workdir)
        self._tools: dict[str, BaseTool] = {tool.name: tool for tool in registered}

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [tool.openai_schema() for tool in self._tools.values()]

    def execute(
        self,
        name: str,
        params: dict[str, Any],
        abort: AbortFlag | None = None,
    ) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(success=False, data={}, error=f"Unknown tool: {name}")
        return tool.execute(params, abort=abort)
