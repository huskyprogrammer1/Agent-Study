"""交互 CLI。不直接改 messages，只调用 Agent.chat / reset / status。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory

from huskyagent.agent import Agent
from huskyagent.call_log import CallLog
from huskyagent.providers.openai_compat import OpenAICompatProvider
from huskyagent.tools.registry import ToolRegistry

_PROMPT = "you> "


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="HuskyAgent Phase 3：工具循环 + 上下文工程")
    parser.add_argument("-p", "--prompt", help="非交互：问一次后退出")
    parser.add_argument("--model", help="覆盖 DEFAULT_MODEL")
    parser.add_argument("--workdir", help="工具工作目录，默认当前目录")
    parser.add_argument("--no-log", action="store_true", help="不写入 calls/*.json")
    args = parser.parse_args(argv)

    try:
        provider = OpenAICompatProvider.from_env(model=args.model)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    workdir = Path(args.workdir).resolve() if args.workdir else Path.cwd()
    call_log = None if args.no_log else CallLog(Path.cwd() / "calls")
    agent = Agent(provider, tools=ToolRegistry(workdir), call_log=call_log)

    print(f"huskyagent · {provider.model} · {workdir} · /quit 退出")
    if call_log is not None:
        print(f"call log: {call_log.relpath}")

    if args.prompt is not None:
        return _run_turn(agent, args.prompt)

    session = _make_prompt_session()
    while True:
        try:
            user_input = _read_line(session)
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not user_input:
            continue
        if user_input in {"/quit", "/exit", "exit"}:
            return 0
        if user_input == "/reset":
            agent.reset()
            print("reset> messages cleared")
            continue
        if user_input == "/status":
            print(agent.status_text())
            continue
        if user_input == "/hint":
            print(agent.hint_text())
            continue
        if user_input == "/help":
            print(
                "/reset   清空上文与工具计数\n"
                "/status  工作目录、工具次数、估计 token\n"
                "/hint    打印本轮将注入的 <system_hint>\n"
                "/quit    退出"
            )
            continue
        code = _run_turn(agent, user_input)
        if code != 0:
            return code
    return 0


def _make_prompt_session() -> PromptSession | None:
    """TTY 用 prompt_toolkit（按显示宽度算光标，CJK 退格正常）；管道仍走 input()。"""
    if not sys.stdin.isatty():
        return None
    return PromptSession(history=InMemoryHistory())


def _read_line(session: PromptSession | None) -> str:
    raw = input(_PROMPT) if session is None else session.prompt(_PROMPT)
    return raw.strip()


def _run_turn(agent: Agent, user_input: str) -> int:
    print("husky> ", end="", flush=True)
    for event in agent.chat(user_input):
        if event.type == "text_delta":
            print(event.delta, end="", flush=True)
        elif event.type == "tool_execution_start":
            print(f"\ntool> {event.name}", flush=True)
        elif event.type == "tool_execution_complete":
            status = "error" if event.error else "ok"
            print(f"tool> {event.name} {status}  {event.content}", flush=True)
            print("husky> ", end="", flush=True)
        elif event.type == "error":
            print(f"\nerror> {event.error}", file=sys.stderr)
            _print_call_line(agent)
            return 1
    print()
    _print_call_line(agent)
    return 0


def _print_call_line(agent: Agent) -> None:
    if agent.call_log is None or agent.last_call_id is None:
        return
    print(f"call> {agent.last_call_id}  {agent.call_log.relpath}")


if __name__ == "__main__":
    raise SystemExit(main())
