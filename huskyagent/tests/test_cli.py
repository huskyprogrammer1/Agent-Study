"""CLI 行编辑：TTY 走 prompt_toolkit，非 TTY 退回 input()。"""

from __future__ import annotations

from prompt_toolkit import PromptSession
from prompt_toolkit.input.defaults import create_pipe_input
from prompt_toolkit.output import DummyOutput

from huskyagent.cli import _read_line


def test_read_line_fallback_strips(monkeypatch) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt: "  我让删掉  ")
    assert _read_line(None) == "我让删掉"


def test_prompt_session_reads_cjk() -> None:
    with create_pipe_input() as pipe_input:
        session = PromptSession(input=pipe_input, output=DummyOutput())
        pipe_input.send_text("创建一个 hello.py\n")
        assert session.prompt("you> ") == "创建一个 hello.py"


def test_prompt_session_backspace_deletes_cjk() -> None:
    with create_pipe_input() as pipe_input:
        session = PromptSession(input=pipe_input, output=DummyOutput())
        pipe_input.send_text("我让\x7f\x7f你好\n")
        assert session.prompt("you> ") == "你好"
