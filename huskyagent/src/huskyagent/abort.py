"""协作取消。不模仿 JS AbortSignal 的全部 API。"""

from __future__ import annotations

import threading


class AbortFlag:
    def __init__(self) -> None:
        self._event = threading.Event()

    def abort(self) -> None:
        self._event.set()

    def clear(self) -> None:
        self._event.clear()

    @property
    def aborted(self) -> bool:
        return self._event.is_set()
