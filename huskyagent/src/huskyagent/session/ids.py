"""Session id 生成与校验。CallLog 共用同一格式，但文件名不必相同。"""

from __future__ import annotations

import re
from datetime import datetime
from uuid import uuid4

# 对齐 pi：字母数字开头结尾，中间允许 . _ -
SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")


def format_session_id(moment: datetime | None = None) -> str:
    now = moment or datetime.now()
    return (
        f"{now.year}{now.month:02d}{now.day:02d}-"
        f"{now.hour:02d}{now.minute:02d}{now.second:02d}-"
        f"{uuid4().hex[:8]}"
    )


def is_valid_session_id(session_id: str) -> bool:
    return bool(SESSION_ID_PATTERN.fullmatch(session_id))
