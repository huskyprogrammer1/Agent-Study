"""线性 JSONL 会话快照。每次 sync 原子重写当前轨迹，不是 append-only 事件源。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from huskyagent.context.hints import is_system_hint
from huskyagent.messages import Message

SESSION_VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SessionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class SessionHeader:
    id: str
    created_at: str
    updated_at: str
    workdir: str
    version: int = SESSION_VERSION
    parent_session_id: str | None = None

    def to_payload(self) -> dict:
        return {
            "kind": "header",
            "version": self.version,
            "id": self.id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "workdir": self.workdir,
            "parent_session_id": self.parent_session_id,
        }

    @classmethod
    def from_payload(cls, payload: dict) -> SessionHeader:
        if payload.get("kind") != "header":
            raise SessionError("invalid_header", "first line is not a header")
        version = payload.get("version")
        if version != SESSION_VERSION:
            raise SessionError("invalid_header", f"unsupported session version: {version}")
        session_id = payload.get("id")
        created_at = payload.get("created_at")
        updated_at = payload.get("updated_at")
        workdir = payload.get("workdir")
        if not isinstance(session_id, str) or not session_id:
            raise SessionError("invalid_header", "header missing id")
        if not isinstance(created_at, str) or not isinstance(updated_at, str):
            raise SessionError("invalid_header", "header missing timestamps")
        if not isinstance(workdir, str) or not workdir:
            raise SessionError("invalid_header", "header missing workdir")
        parent = payload.get("parent_session_id")
        if parent is not None and not isinstance(parent, str):
            raise SessionError("invalid_header", "invalid parent_session_id")
        return cls(
            id=session_id,
            created_at=created_at,
            updated_at=updated_at,
            workdir=workdir,
            version=version,
            parent_session_id=parent,
        )


def read_header(path: Path) -> SessionHeader:
    if not path.is_file():
        raise SessionError("not_found", f"Session not found: {path.stem}")
    with path.open(encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SessionError("invalid_header", f"header is not valid JSON: {exc}") from exc
            if not isinstance(payload, dict):
                raise SessionError("invalid_header", "header is not a JSON object")
            return SessionHeader.from_payload(payload)
    raise SessionError("invalid_header", f"session file has no header: {path}")


def _canonical_messages(messages: list[Message]) -> list[Message]:
    return [message for message in messages if not is_system_hint(message.get("content") or "")]


class SessionStore:
    """一份 Session 文件。sync 用临时文件 + os.replace，避免写到一半留下半份轨迹。"""

    def __init__(self, path: Path, header: SessionHeader) -> None:
        self.path = path
        self.header = header
        self.load_warnings: list[str] = []

    def sync(self, messages: list[Message]) -> None:
        self.header.updated_at = _now()
        lines = [json.dumps(self.header.to_payload(), ensure_ascii=False)]
        for message in _canonical_messages(messages):
            lines.append(json.dumps({"kind": "message", "message": message}, ensure_ascii=False))
        text = "\n".join(lines) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.path)

    def load_messages(self) -> list[Message]:
        """读回轨迹。最后一行 JSON 残缺则跳过；hint 即使误写入也不进结果。"""
        self.load_warnings = []
        if not self.path.is_file():
            raise SessionError("not_found", f"Session not found: {self.header.id}")
        raw_lines = self.path.read_text(encoding="utf-8").splitlines()
        nonempty = [(index, line) for index, line in enumerate(raw_lines) if line.strip()]
        messages: list[Message] = []
        for position, (index, line) in enumerate(nonempty):
            is_last = position == len(nonempty) - 1
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                if is_last:
                    self.load_warnings.append("skipped truncated last line")
                    continue
                raise SessionError("invalid_payload", f"invalid JSON at line {index + 1}") from None
            if not isinstance(payload, dict):
                if is_last:
                    self.load_warnings.append("skipped truncated last line")
                    continue
                raise SessionError("invalid_payload", f"non-object at line {index + 1}")
            kind = payload.get("kind")
            if kind == "header":
                continue
            if kind != "message":
                continue
            message = payload.get("message")
            if not isinstance(message, dict) or "role" not in message:
                continue
            messages.append(message)  # type: ignore[arg-type]
        return _canonical_messages(messages)
