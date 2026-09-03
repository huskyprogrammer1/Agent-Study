"""read / write 工具单测。一律用 tmp_path，不碰仓库源码。"""

from __future__ import annotations

from huskyagent.tools.registry import ToolRegistry


def test_write_then_read_roundtrip(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    written = registry.execute("write", {"path": "hello.py", "content": "print('hi')\n"})
    assert written.success
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('hi')\n"

    read = registry.execute("read", {"path": "hello.py"})
    assert read.success
    assert read.data["total_lines"] == 1
    assert read.data["content"] == "1|print('hi')"


def test_read_missing_file_is_error(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("read", {"path": "nope.txt"})
    assert result.success is False
    assert "not found" in result.error.lower()


def test_read_offset_and_limit(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "lines.txt", "content": "a\nb\nc\nd\n"})
    result = registry.execute("read", {"path": "lines.txt", "offset": 2, "limit": 2})
    assert result.success
    assert result.data["content"] == "2|b\n3|c"
    assert result.data["start_line"] == 2
    assert result.data["end_line"] == 3
    assert result.data["total_lines"] == 4


def test_write_creates_parent_directories(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("write", {"path": "src/pkg/mod.py", "content": "x = 1\n"})
    assert result.success
    assert (tmp_path / "src" / "pkg" / "mod.py").is_file()


def test_write_overwrites_existing_file(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "a.txt", "content": "old"})
    result = registry.execute("write", {"path": "a.txt", "content": "new"})
    assert result.success
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "new"


def test_relative_paths_use_workdir(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "nested/f.txt", "content": "ok"})
    result = registry.execute("read", {"path": "nested/f.txt"})
    assert result.success
    assert result.data["content"] == "1|ok"


def test_absolute_path_roundtrip(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    abs_path = str(tmp_path / "abs.txt")
    registry.execute("write", {"path": abs_path, "content": "abs"})
    result = registry.execute("read", {"path": abs_path})
    assert result.success
    assert result.data["content"] == "1|abs"


def test_read_directory_is_error(tmp_path):
    (tmp_path / "subdir").mkdir()
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("read", {"path": "subdir"})
    assert result.success is False
    assert "not a file" in result.error.lower()


def test_read_binary_is_error(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"hello\x00world")
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("read", {"path": "blob.bin"})
    assert result.success is False
    assert "binary" in result.error.lower()


def test_read_empty_file(tmp_path):
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("read", {"path": "empty.txt"})
    assert result.success
    assert result.data["total_lines"] == 0
    assert result.data["content"] == ""


def test_write_python_syntax_check(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    ok = registry.execute("write", {"path": "ok.py", "content": "x = 1\n"})
    assert ok.success
    assert ok.data["syntax_check"] == {"language": "python", "has_errors": False}

    bad = registry.execute("write", {"path": "bad.py", "content": "def oops(\n"})
    assert bad.success  # 文件仍写入
    assert bad.data["syntax_check"]["has_errors"] is True
    assert (tmp_path / "bad.py").exists()


def test_write_to_directory_is_error(tmp_path):
    (tmp_path / "dir").mkdir()
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("write", {"path": "dir", "content": "nope"})
    assert result.success is False
    assert "directory" in result.error.lower()


def test_unknown_tool(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("grep", {"pattern": "x"})
    assert result.success is False
    assert "unknown tool" in result.error.lower()


def test_missing_required_param(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("read", {})
    assert result.success is False


def test_openai_schemas_include_four_tools(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    names = [item["function"]["name"] for item in registry.openai_schemas()]
    assert names == ["read", "write", "edit", "bash"]
    schemas = {item["function"]["name"]: item for item in registry.openai_schemas()}
    assert schemas["read"]["type"] == "function"
    assert "path" in schemas["read"]["function"]["parameters"]["required"]
    assert schemas["write"]["function"]["parameters"]["required"] == ["path", "content"]
    assert schemas["edit"]["function"]["parameters"]["required"] == ["path", "old_string", "new_string"]
    assert schemas["bash"]["function"]["parameters"]["required"] == ["command"]


def test_read_write_edit_roundtrip(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    written = registry.execute("write", {"path": "app.py", "content": "print('old')\n"})
    assert written.success
    edited = registry.execute(
        "edit",
        {"path": "app.py", "old_string": "print('old')", "new_string": "print('new')"},
    )
    assert edited.success
    assert edited.data["replacements"] == 1
    read = registry.execute("read", {"path": "app.py"})
    assert read.success
    assert "print('new')" in read.data["content"]
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "print('new')\n"


def test_edit_fails_if_not_unique(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "a.txt", "content": "x = 1\nx = 2\n"})
    result = registry.execute(
        "edit",
        {"path": "a.txt", "old_string": "x = ", "new_string": "y = "},
    )
    assert result.success is False
    assert "times" in result.error
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x = 1\nx = 2\n"


def test_edit_replace_all(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "a.txt", "content": "x = 1\nx = 2\n"})
    result = registry.execute(
        "edit",
        {"path": "a.txt", "old_string": "x = ", "new_string": "y = ", "replace_all": True},
    )
    assert result.success
    assert result.data["replacements"] == 2
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "y = 1\ny = 2\n"


def test_edit_string_not_found(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    registry.execute("write", {"path": "a.txt", "content": "hello"})
    result = registry.execute(
        "edit",
        {"path": "a.txt", "old_string": "missing", "new_string": "x"},
    )
    assert result.success is False
    assert "not found" in result.error.lower()


def test_bash_runs_in_workdir(tmp_path):
    import sys

    registry = ToolRegistry(workdir=tmp_path)
    (tmp_path / "hello.py").write_text("print('hi')\n", encoding="utf-8")
    result = registry.execute("bash", {"command": f"{sys.executable} hello.py"})
    assert result.success
    assert result.data["exit_code"] == 0
    assert "hi" in result.data["stdout"]


def test_bash_nonzero_is_error(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("bash", {"command": "exit 7"})
    assert result.success is False
    assert result.data["exit_code"] == 7
    assert "7" in result.error


def test_bash_timeout(tmp_path):
    registry = ToolRegistry(workdir=tmp_path)
    result = registry.execute("bash", {"command": "sleep 5", "timeout_sec": 0.3})
    assert result.success is False
    assert "timed out" in result.error.lower()
