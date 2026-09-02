"""截断：head 留给 read，tail 留给 bash。"""

from huskyagent.context.truncate import truncate_head, truncate_tail
from huskyagent.tools.registry import ToolRegistry


def test_no_truncation_when_short() -> None:
    result = truncate_head("hello")
    assert result.truncated is False
    assert result.text == "hello"
    assert result.original_chars == 5


def test_truncate_head_marks_original_length() -> None:
    text = "a\n" * 50
    result = truncate_head(text, max_chars=20, max_lines=100)
    assert result.truncated is True
    assert result.truncated_by == "chars"
    assert result.original_chars == len(text)
    assert result.original_lines == 50
    assert "original" in result.text
    assert result.text.startswith("a\n")


def test_truncate_tail_keeps_end() -> None:
    text = "\n".join(f"line{i}" for i in range(10))
    result = truncate_tail(text, max_chars=10_000, max_lines=3)
    assert result.truncated is True
    assert "line9" in result.text
    assert "line0" not in result.text.split("...")[0]
    assert result.original_lines == 10


def test_bash_truncates_long_stdout(tmp_path) -> None:
    import sys

    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute(
        "bash",
        {"command": f"{sys.executable} -c \"print('x' * 40000)\""},
    )
    assert result.success
    assert result.data.get("truncated") is True
    assert "original" in result.data["stdout"]
    assert "4000" in result.data["stdout"]
