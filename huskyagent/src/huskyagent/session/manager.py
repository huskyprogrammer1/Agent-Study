"""创建 / 打开 / 列出 Session。列表只读 header，不加载全文。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from huskyagent.session.ids import format_session_id, is_valid_session_id
from huskyagent.session.store import SessionError, SessionHeader, SessionStore, read_header


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class SessionInfo:
    id: str
    workdir: str
    created_at: str
    updated_at: str
    mtime: float
    path: Path


class SessionManager:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def create(self, workdir: Path, session_id: str | None = None) -> SessionStore:
        sid = session_id or format_session_id()
        if not is_valid_session_id(sid):
            raise SessionError("invalid_id", f"invalid session id: {sid}")
        path = self._path_for(sid)
        if path.exists():
            raise SessionError("already_exists", f"Session already exists: {sid}")
        now = _now()
        header = SessionHeader(
            id=sid,
            created_at=now,
            updated_at=now,
            workdir=str(Path(workdir).resolve()),
        )
        store = SessionStore(path, header)
        store.sync([])
        return store

    def load(self, session_id: str) -> SessionStore:
        if not is_valid_session_id(session_id):
            raise SessionError("invalid_id", f"invalid session id: {session_id}")
        path = self._path_for(session_id)
        if not path.is_file():
            raise SessionError("not_found", f"Session not found: {session_id}")
        header = read_header(path)
        if header.id != session_id:
            raise SessionError("invalid_header", f"Session id does not match header: {session_id}")
        return SessionStore(path, header)

    def latest(self, workdir: Path | None = None) -> SessionStore | None:
        infos = self.list(workdir)
        if not infos:
            return None
        return self.load(infos[0].id)

    def list(self, workdir: Path | None = None) -> list[SessionInfo]:
        if not self.directory.is_dir():
            return []
        wanted = str(Path(workdir).resolve()) if workdir is not None else None
        infos: list[SessionInfo] = []
        for path in self.directory.glob("*.jsonl"):
            try:
                header = read_header(path)
            except SessionError:
                continue
            if wanted is not None and header.workdir != wanted:
                continue
            infos.append(
                SessionInfo(
                    id=header.id,
                    workdir=header.workdir,
                    created_at=header.created_at,
                    updated_at=header.updated_at,
                    mtime=path.stat().st_mtime,
                    path=path,
                )
            )
        infos.sort(key=lambda item: item.mtime, reverse=True)
        return infos

    def check_workdir(self, store: SessionStore, workdir: Path) -> None:
        expected = Path(store.header.workdir)
        got = Path(workdir).resolve()
        if expected != got:
            raise SessionError(
                "workdir_mismatch",
                f"session workdir is {expected}, got {got}",
            )

    def _path_for(self, session_id: str) -> Path:
        return self.directory / f"{session_id}.jsonl"
