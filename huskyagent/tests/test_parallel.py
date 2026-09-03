"""并行预检串行、执行并行、messages 保序。不消耗 API Key。"""

from __future__ import annotations

import threading
import time

from huskyagent.abort import AbortFlag
from huskyagent.agent import Agent
from huskyagent.providers.base import StreamEvent
from huskyagent.tools.base import BaseTool
from huskyagent.tools.registry import ToolRegistry


class ScriptedToolProvider:
    def __init__(self, rounds: list[tuple[str, list]]) -> None:
        self.rounds = rounds
        self.calls: list[tuple] = []
        self._index = 0

    def stream(self, messages, system, tools=None):
        self.calls.append((system, [dict(m) for m in messages], tools))
        text, tool_calls = self.rounds[self._index]
        self._index += 1
        yield StreamEvent(type="done", content=text, tool_calls=tuple(tool_calls))


class SlowTool(BaseTool):
    description = "Sleep then return. For parallel tests."
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "additionalProperties": True,
    }

    def __init__(self, workdir, name: str, delay: float, execution_mode: str = "parallel") -> None:
        super().__init__(workdir)
        self.name = name
        self.delay = delay
        self.execution_mode = execution_mode
        self.starts: list[float] = []
        self._lock = threading.Lock()

    def _execute_impl(self, params, abort: AbortFlag | None = None) -> dict:
        with self._lock:
            self.starts.append(time.monotonic())
        deadline = time.monotonic() + self.delay
        while time.monotonic() < deadline:
            if abort is not None and abort.aborted:
                return {"error": "Operation aborted"}
            time.sleep(0.02)
        return {"path": params.get("path", self.name), "slept": self.delay}


def test_parallel_reads_overlap(tmp_path):
    delay = 0.3
    slow = SlowTool(tmp_path, "read", delay, execution_mode="parallel")
    provider = ScriptedToolProvider(
        [
            (
                "",
                [
                    {"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'},
                    {"id": "c2", "name": "read", "arguments": '{"path": "b.txt"}'},
                ],
            ),
            ("done", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path, tools=[slow]))
    t0 = time.monotonic()
    list(agent.chat("read both"))
    elapsed = time.monotonic() - t0
    assert elapsed < delay * 1.7
    assert [m["role"] for m in agent.messages] == ["user", "assistant", "tool", "tool", "assistant"]
    assert agent.messages[2]["tool_call_id"] == "c1"
    assert agent.messages[3]["tool_call_id"] == "c2"
    assert len(slow.starts) == 2
    assert abs(slow.starts[0] - slow.starts[1]) < delay / 2


def test_write_forces_sequential_batch(tmp_path):
    delay = 0.25
    slow_read = SlowTool(tmp_path, "read", delay, execution_mode="parallel")
    slow_write = SlowTool(tmp_path, "write", delay, execution_mode="sequential")
    provider = ScriptedToolProvider(
        [
            (
                "",
                [
                    {"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'},
                    {"id": "c2", "name": "write", "arguments": '{"path": "b.txt", "content": "x"}'},
                ],
            ),
            ("done", []),
        ]
    )
    agent = Agent(provider, tools=ToolRegistry(tmp_path, tools=[slow_read, slow_write]))
    t0 = time.monotonic()
    list(agent.chat("mix"))
    elapsed = time.monotonic() - t0
    assert elapsed >= delay * 1.7
    assert agent.messages[2]["tool_call_id"] == "c1"
    assert agent.messages[3]["tool_call_id"] == "c2"
    assert slow_write.starts[0] - slow_read.starts[0] >= delay * 0.8
