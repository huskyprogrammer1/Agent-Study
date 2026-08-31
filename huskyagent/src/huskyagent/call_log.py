"""把每次 LLM 请求/响应记到 calls/*.json，对齐 zero-to-agent 的 call log。"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4


def format_session_id(moment: datetime | None = None) -> str:
    now = moment or datetime.now()
    return (
        f"{now.year}{now.month:02d}{now.day:02d}-"
        f"{now.hour:02d}{now.minute:02d}{now.second:02d}-"
        f"{uuid4().hex[:8]}"
    )


class CallLog:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.started_at = datetime.now().astimezone()
        self.session_id = format_session_id(self.started_at)
        self.path = directory / f"{self.session_id}.json"
        self._next_call_id = 1
        self._data: dict[str, Any] = {
            "sessionId": self.session_id,
            "startedAt": self.started_at.isoformat(),
            "records": [],
        }
        directory.mkdir(parents=True, exist_ok=True)
        self._save()

    @property
    def relpath(self) -> str:
        try:
            return str(self.path.relative_to(Path.cwd()))
        except ValueError:
            return str(self.path)

    def record_request(self, body: dict[str, Any]) -> int:
        call_id = self._next_call_id
        self._next_call_id += 1
        self._append(call_id, "model_request", body)
        return call_id

    def record_response(self, call_id: int, body: dict[str, Any]) -> None:
        self._append(call_id, "model_response", body)

    def _append(self, call_id: int, record_type: Literal["model_request", "model_response"], body: Any) -> None:
        records: list[dict[str, Any]] = self._data["records"]
        records.append(
            {
                "sequence": len(records) + 1,
                "callId": call_id,
                "type": record_type,
                "recordedAt": datetime.now().astimezone().isoformat(),
                "body": deepcopy(body),
            }
        )
        self._save()

    def _save(self) -> None:
        self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
