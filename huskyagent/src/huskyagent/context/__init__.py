"""上下文工程：状态栏、截断、窗口化压缩。"""

from huskyagent.context.compaction import COMPRESSED_PREFIX, WindowedCompactor
from huskyagent.context.hints import (
    HINT_OPEN,
    SystemHints,
    SystemState,
    is_system_hint,
    wrap_hint,
)
from huskyagent.context.truncate import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_LINES,
    TruncationResult,
    truncate_head,
    truncate_tail,
)

__all__ = [
    "COMPRESSED_PREFIX",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_MAX_LINES",
    "HINT_OPEN",
    "SystemHints",
    "SystemState",
    "TruncationResult",
    "WindowedCompactor",
    "is_system_hint",
    "truncate_head",
    "truncate_tail",
    "wrap_hint",
]
