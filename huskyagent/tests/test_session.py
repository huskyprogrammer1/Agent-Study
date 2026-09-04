"""Session JSONL：快照重写、恢复计数、hint 不落盘。不写家目录。"""

from __future__ import annotations

from pathlib import Path

import pytest

from huskyagent.agent import Agent, counts_from_messages
from huskyagent.cli import open_session
from huskyagent.context.compaction import COMPRESSED_PREFIX, WindowedCompactor
from huskyagent.context.hints import wrap_hint
from huskyagent.messages import assistant_message, tool_message, user_message
from huskyagent.providers.base import StreamEvent
from huskyagent.session import SessionError, SessionManager, SessionStore, format_session_id
from huskyagent.session.store import read_header
from huskyagent.tools.registry import ToolRegistry


class MockProvider:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self._index = 0

    def stream(self, messages, system, tools=None):
        text = self.replies[self._index]
        self._index += 1
        yield StreamEvent(type="text_delta", delta=text)
        yield StreamEvent(type="done", content=text)


def _store(tmp_path: Path, workdir: Path | None = None) -> SessionStore:
    manager = SessionManager(tmp_path)
    return manager.create(workdir or tmp_path)


def test_sync_roundtrip(tmp_path: Path) -> None:
    store = _store(tmp_path)
    messages = [
        user_message("read it"),
        assistant_message(
            "ok",
            tool_calls=[{"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'}],
        ),
        tool_message("c1", '{"success": true}'),
    ]
    store.sync(messages)
    raw = store.path.read_text(encoding="utf-8")
    first = raw.splitlines()[0]
    assert '"kind": "header"' in first
    assert store.header.id in first
    loaded = store.load_messages()
    assert [item["role"] for item in loaded] == ["user", "assistant", "tool"]
    assert loaded[0]["content"] == "read it"
    assert loaded[1]["tool_calls"][0]["id"] == "c1"
    assert loaded[2]["tool_call_id"] == "c1"
    assert loaded[2]["content"] == '{"success": true}'
    assert not store.path.with_name(store.path.name + ".tmp").exists()


def test_hint_not_persisted(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.sync(
        [
            user_message("hello"),
            user_message(wrap_hint("secret state")),
            assistant_message("hi"),
        ]
    )
    text = store.path.read_text(encoding="utf-8")
    assert "<system_hint>" not in text
    loaded = store.load_messages()
    assert [item["role"] for item in loaded] == ["user", "assistant"]
    assert loaded[0]["content"] == "hello"


def test_compacted_content_is_what_is_saved(tmp_path: Path) -> None:
    store = _store(tmp_path)
    agent = Agent(
        MockProvider(["ok"]),
        tools=ToolRegistry(tmp_path),
        compactor=WindowedCompactor(max_tokens=50, keep_recent_tool_results=1),
        on_messages_changed=store.sync,
    )
    agent.messages = [
        user_message("goal"),
        assistant_message("t", tool_calls=[{"id": "c1", "name": "read", "arguments": "{}"}]),
        tool_message("c1", "P" * 4000),
        assistant_message("t", tool_calls=[{"id": "c2", "name": "read", "arguments": "{}"}]),
        tool_message("c2", "recent"),
    ]
    agent.transform_context()
    loaded = store.load_messages()
    assert loaded[2]["content"].startswith(COMPRESSED_PREFIX)
    assert loaded[4]["content"] == "recent"
    assert all("<system_hint>" not in (item.get("content") or "") for item in loaded)


def test_restore_rebuilds_tool_counts(tmp_path: Path) -> None:
    messages = [
        user_message("x"),
        assistant_message(
            "",
            tool_calls=[
                {"id": "c1", "name": "bash", "arguments": "{}"},
                {"id": "c2", "name": "bash", "arguments": "{}"},
            ],
        ),
        tool_message("c1", "blocked"),
        tool_message("c2", "blocked"),
    ]
    assert counts_from_messages(messages)["bash"] == 2
    agent = Agent(MockProvider(["ok"]), tools=ToolRegistry(tmp_path))
    agent.restore(messages)
    assert agent.hints.state.tool_call_counts["bash"] == 2
    assert [item["role"] for item in agent.messages] == ["user", "assistant", "tool", "tool"]


def test_load_skips_truncated_last_line(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.sync([user_message("keep me"), assistant_message("ok")])
    with store.path.open("a", encoding="utf-8") as handle:
        handle.write("{")
    loaded = store.load_messages()
    assert [item["role"] for item in loaded] == ["user", "assistant"]
    assert loaded[0]["content"] == "keep me"
    assert store.load_warnings == ["skipped truncated last line"]


def test_workdir_mismatch_refused(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    store = manager.create(other)
    with pytest.raises(SessionError) as exc:
        manager.check_workdir(store, tmp_path)
    assert exc.value.code == "workdir_mismatch"
    with pytest.raises(SessionError):
        open_session(
            manager,
            workdir=tmp_path,
            workdir_explicit=True,
            session_id=store.header.id,
            continue_session=False,
            no_session=False,
        )


def test_session_id_uses_header_workdir_when_unspecified(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    store = manager.create(project)
    opened, workdir = open_session(
        manager,
        workdir=tmp_path,
        workdir_explicit=False,
        session_id=store.header.id,
        continue_session=False,
        no_session=False,
    )
    assert opened is not None
    assert opened.header.id == store.header.id
    assert workdir == project.resolve()


def test_reset_keeps_old_file(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    holder: dict[str, SessionStore] = {}
    holder["store"] = manager.create(tmp_path)

    def on_changed(messages) -> None:
        holder["store"].sync(messages)

    agent = Agent(MockProvider(["ok"]), on_messages_changed=on_changed)
    list(agent.chat("hi"))
    old_store = holder["store"]
    old_text = old_store.path.read_text(encoding="utf-8")
    holder["store"] = manager.create(tmp_path)
    agent.reset()
    assert old_store.path.read_text(encoding="utf-8") == old_text
    assert "hi" in old_text
    assert holder["store"].load_messages() == []
    assert agent.messages == []


def test_missing_session_id_errors(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    with pytest.raises(SessionError) as exc:
        manager.load("nope-nope-nope1")
    assert exc.value.code == "not_found"


def test_restore_repairs_unpaired_tool_calls(tmp_path: Path) -> None:
    store = _store(tmp_path)
    agent = Agent(
        MockProvider(["ok"]),
        tools=ToolRegistry(tmp_path),
        on_messages_changed=store.sync,
    )
    agent.restore(
        [
            user_message("go"),
            assistant_message(
                "",
                tool_calls=[{"id": "c1", "name": "read", "arguments": '{"path": "a.txt"}'}],
            ),
        ]
    )
    assert [item["role"] for item in agent.messages] == ["user", "assistant", "tool"]
    assert agent.messages[2]["tool_call_id"] == "c1"
    assert "aborted" in agent.messages[2]["content"].lower()
    loaded = store.load_messages()
    assert len(loaded) == 3
    assert loaded[2]["tool_call_id"] == "c1"


def test_continue_session_picks_latest_for_workdir(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    first = manager.create(tmp_path)
    first.sync([user_message("old")])
    second = manager.create(tmp_path)
    second.sync([user_message("new")])
    other_dir = tmp_path / "elsewhere"
    other_dir.mkdir()
    other = manager.create(other_dir)
    other.sync([user_message("other project")])

    opened, workdir = open_session(
        manager,
        workdir=tmp_path,
        workdir_explicit=True,
        session_id=None,
        continue_session=True,
        no_session=False,
    )
    assert workdir == tmp_path.resolve()
    assert opened is not None
    assert opened.header.id == second.header.id
    assert opened.load_messages()[0]["content"] == "new"


def test_no_session_does_not_write(tmp_path: Path) -> None:
    manager = SessionManager(tmp_path)
    store, workdir = open_session(
        manager,
        workdir=tmp_path,
        workdir_explicit=True,
        session_id=None,
        continue_session=False,
        no_session=True,
    )
    assert store is None
    assert workdir == tmp_path.resolve()
    assert list(tmp_path.glob("*.jsonl")) == []


def test_format_session_id_is_valid() -> None:
    from huskyagent.session.ids import is_valid_session_id

    assert is_valid_session_id(format_session_id())


def test_read_header_matches_filename(tmp_path: Path) -> None:
    store = _store(tmp_path)
    header = read_header(store.path)
    assert header.id == store.header.id
    assert header.workdir == str(tmp_path.resolve())
    assert header.version == 1
