"""交互 CLI。不直接改 messages，只调用 Agent.chat / continue_turn / reset / status。"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory

from huskyagent.agent import Agent
from huskyagent.call_log import CallLog
from huskyagent.providers.base import StreamEvent
from huskyagent.providers.openai_compat import OpenAICompatProvider
from huskyagent.sandbox.policy import BeforeToolCall, default_before_tool_call
from huskyagent.session import SessionError, SessionManager, SessionStore, default_session_dir
from huskyagent.tools.registry import ToolRegistry

_PROMPT = "you> "


@dataclass
class SessionBinding:
    store: SessionStore | None = None

    def sync(self, messages) -> None:
        if self.store is not None:
            self.store.sync(messages)

    def label(self) -> str:
        if self.store is None:
            return "(ephemeral)"
        return f"{self.store.header.id}  {self.store.path}"


def _confirm_command(command: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(f"allow bash? {command}\n[y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in {"y", "yes"}


def _before_tool_call(interactive: bool):
    if not interactive:
        return default_before_tool_call

    def hook(ctx: BeforeToolCall):
        return default_before_tool_call(ctx, confirm=_confirm_command)

    return hook


def _use_color() -> bool:
    return sys.stdout.isatty() and sys.stderr.isatty()


def _paint(code: str, text: str) -> str:
    if not _use_color():
        return text
    return f"\033[{code}m{text}\033[0m"


def open_session(
    manager: SessionManager,
    *,
    workdir: Path,
    workdir_explicit: bool,
    session_id: str | None,
    continue_session: bool,
    no_session: bool,
) -> tuple[SessionStore | None, Path]:
    """返回 (store, 实际 workdir)。--session-id 未给 --workdir 时用 header。"""
    if no_session:
        return None, workdir
    if session_id:
        store = manager.load(session_id)
        header_workdir = Path(store.header.workdir)
        if workdir_explicit:
            manager.check_workdir(store, workdir)
            return store, workdir
        return store, header_workdir
    if continue_session:
        store = manager.latest(workdir)
        if store is None:
            store = manager.create(workdir)
        return store, workdir
    return manager.create(workdir), workdir


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="HuskyAgent Phase 5：会话持久化")
    parser.add_argument("-p", "--prompt", help="非交互：问一次后退出")
    parser.add_argument("--model", help="覆盖 DEFAULT_MODEL")
    parser.add_argument("--workdir", help="工具工作目录，默认当前目录")
    parser.add_argument("--no-log", action="store_true", help="不写入 calls/*.json")
    parser.add_argument("--session-dir", help="Session JSONL 目录，默认 ~/.huskyagent/sessions")
    session_group = parser.add_mutually_exclusive_group()
    session_group.add_argument("--session-id", help="恢复已有 Session；不存在则失败")
    session_group.add_argument(
        "-c",
        "--continue-session",
        action="store_true",
        help="恢复当前 workdir 下最近一次 Session；没有则新建",
    )
    session_group.add_argument("--no-session", action="store_true", help="不写 Session 文件")
    args = parser.parse_args(argv)

    try:
        provider = OpenAICompatProvider.from_env(model=args.model)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    requested_workdir = Path(args.workdir).resolve() if args.workdir else Path.cwd()
    session_dir = Path(args.session_dir).expanduser() if args.session_dir else default_session_dir()
    manager = SessionManager(session_dir)
    try:
        store, workdir = open_session(
            manager,
            workdir=requested_workdir,
            workdir_explicit=args.workdir is not None,
            session_id=args.session_id,
            continue_session=args.continue_session,
            no_session=args.no_session,
        )
    except SessionError as exc:
        print(f"error> {exc}", file=sys.stderr)
        return 1

    call_log = None if args.no_log else CallLog(Path.cwd() / "calls")
    interactive = args.prompt is None
    binding = SessionBinding(store=store)
    agent = Agent(
        provider,
        tools=ToolRegistry(workdir),
        call_log=call_log,
        before_tool_call=_before_tool_call(interactive),
        on_messages_changed=binding.sync,
    )
    agent.session_label = binding.label()
    if store is not None:
        restored = store.load_messages()
        for warning in store.load_warnings:
            print(f"session> {warning}", file=sys.stderr)
        if restored:
            agent.restore(restored)

    print(f"huskyagent · {provider.model} · {workdir} · /quit 退出")
    print(f"session: {binding.label()}")
    if call_log is not None:
        print(f"call log: {call_log.relpath}")

    if args.prompt is not None:
        return _consume_stream(agent, agent.chat(args.prompt))

    prompt_session = _make_prompt_session()
    while True:
        try:
            user_input = _read_line(prompt_session)
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not user_input:
            continue
        if user_input in {"/quit", "/exit", "exit"}:
            return 0
        if user_input == "/reset":
            if args.no_session:
                agent.reset()
                print("reset> messages cleared")
                continue
            try:
                binding.store = manager.create(workdir)
            except SessionError as exc:
                print(f"error> {exc}", file=sys.stderr)
                return 1
            agent.session_label = binding.label()
            agent.reset()
            print(f"reset> new session {binding.store.header.id}")
            continue
        if user_input == "/status":
            print(agent.status_text())
            continue
        if user_input == "/session":
            print(binding.label())
            continue
        if user_input == "/sessions":
            _print_sessions(manager, workdir)
            continue
        if user_input == "/hint":
            print(agent.hint_text())
            continue
        if user_input == "/continue":
            code = _consume_stream(agent, agent.continue_turn())
            if code != 0:
                return code
            continue
        if user_input == "/help":
            print(
                "/reset     新 Session 文件并清空上文（旧文件保留）\n"
                "/session   当前 session id 与路径\n"
                "/sessions  列出当前工作目录的 session\n"
                "/status    工作目录、工具次数、估计 token、session\n"
                "/hint      打印本轮将注入的 <system_hint>\n"
                "/continue  不追加用户消息，从当前轨迹再跑\n"
                "/quit      退出\n"
                "Ctrl+C     提示符上退出；一轮进行中则中断当前 turn"
            )
            continue
        code = _consume_stream(agent, agent.chat(user_input))
        if code != 0:
            return code
    return 0


def _print_sessions(manager: SessionManager, workdir: Path) -> None:
    infos = manager.list(workdir)
    if not infos:
        print("sessions> (none)")
        return
    for info in infos:
        print(f"{info.id}  {info.updated_at}  {info.path}")


def _make_prompt_session() -> PromptSession | None:
    """TTY 用 prompt_toolkit（按显示宽度算光标，CJK 退格正常）；管道仍走 input()。"""
    if not sys.stdin.isatty():
        return None
    return PromptSession(history=InMemoryHistory())


def _read_line(session: PromptSession | None) -> str:
    raw = input(_PROMPT) if session is None else session.prompt(_PROMPT)
    return raw.strip()


def _consume_stream(agent: Agent, stream: Iterator[StreamEvent]) -> int:
    print("husky> ", end="", flush=True)
    try:
        for event in stream:
            if event.type == "text_delta":
                print(event.delta, end="", flush=True)
            elif event.type == "tool_execution_start":
                print(f"\n{_paint('36', 'tool>')} {event.name}", flush=True)
            elif event.type == "tool_execution_complete":
                status = _paint("31", "error") if event.error else _paint("32", "ok")
                print(f"{_paint('36', 'tool>')} {event.name} {status}  {event.content}", flush=True)
                print("husky> ", end="", flush=True)
            elif event.type == "error":
                if event.error == "aborted":
                    print(
                        f"\n{_paint('33', 'aborted>')} interrupted; /continue to retry, or type a new message"
                    )
                    _print_call_line(agent)
                    return 0
                print(f"\n{_paint('31', 'error>')} {event.error}", file=sys.stderr)
                _print_call_line(agent)
                return 1
    except KeyboardInterrupt:
        agent.abort()
        print(f"\n{_paint('33', 'aborted>')} interrupted; /continue to retry, or type a new message")
        return 0
    print()
    _print_call_line(agent)
    return 0


def _print_call_line(agent: Agent) -> None:
    if agent.call_log is None or agent.last_call_id is None:
        return
    print(f"call> {agent.last_call_id}  {agent.call_log.relpath}")


if __name__ == "__main__":
    raise SystemExit(main())
