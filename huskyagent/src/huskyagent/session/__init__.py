"""会话持久化：线性 JSONL 快照，与 CallLog / 用户记忆分家。"""

from pathlib import Path

from huskyagent.session.ids import format_session_id, is_valid_session_id
from huskyagent.session.manager import SessionInfo, SessionManager
from huskyagent.session.store import SessionError, SessionHeader, SessionStore


def default_session_dir() -> Path:
    return Path.home() / ".huskyagent" / "sessions"


__all__ = [
    "SessionError",
    "SessionHeader",
    "SessionInfo",
    "SessionManager",
    "SessionStore",
    "default_session_dir",
    "format_session_id",
    "is_valid_session_id",
]
