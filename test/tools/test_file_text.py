"""文件文本保真与编码拒绝的测试：BOM 对模型隐藏、非 UTF-8 直接拒绝。

Seam 只取工具公开调用边界（run）。
"""
import pytest

from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import ReadTool
from agents.tools.response import ToolStatus

_BOM = b"\xef\xbb\xbf"


@pytest.fixture
def sandbox(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _policy(ws):
    return build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))


def _read(ws, path, **params):
    return ReadTool(project_root=str(ws), policy=_policy(ws)).run(
        {"path": path, **params}
    )


def test_read_strips_bom(sandbox):
    ws = sandbox
    (ws / "bom.txt").write_bytes(_BOM + "hello\nworld\n".encode("utf-8"))

    resp = _read(ws, "bom.txt")

    assert resp.status is ToolStatus.SUCCESS
    assert "\ufeff" not in resp.data["content"]
    assert resp.data["content"] == "hello\nworld\n"
    assert resp.data["total_lines"] == 2


def test_read_plain_file_unchanged(sandbox):
    ws = sandbox
    (ws / "plain.txt").write_bytes("hello\n".encode("utf-8"))

    resp = _read(ws, "plain.txt")

    assert resp.status is ToolStatus.SUCCESS
    assert resp.data["content"] == "hello\n"


def test_read_non_utf8_rejected(sandbox):
    ws = sandbox
    (ws / "gbk.txt").write_bytes("中文内容\n".encode("gbk"))

    resp = _read(ws, "gbk.txt")

    assert resp.status is ToolStatus.ERROR
    assert resp.error_info["code"] == "BINARY_FILE"


def test_read_divides_lines_only_on_line_breaks(sandbox):
    """\\f 等字符不是行尾；行数与 offset 必须和旧实现一致。"""
    ws = sandbox
    (ws / "page.py").write_bytes(b"title\n\x0c\nbody\n")

    resp = _read(ws, "page.py")

    assert resp.status is ToolStatus.SUCCESS
    assert resp.data["total_lines"] == 3
    assert resp.data["content"] == "title\n\x0c\nbody\n"

    paged = _read(ws, "page.py", offset=1, limit=1)
    assert paged.status is ToolStatus.SUCCESS
    assert paged.data["lines"] == 1
    assert paged.data["content"] == "\x0c\n"


def test_read_result_has_no_metadata_fields(sandbox):
    ws = sandbox
    (ws / "plain.txt").write_bytes("hello\n".encode("utf-8"))

    resp = _read(ws, "plain.txt")

    assert resp.status is ToolStatus.SUCCESS
    assert "file_mtime_ms" not in resp.data
    assert "file_size_bytes" not in resp.data


def test_registry_has_no_read_metadata_channel():
    from agents.tools.registry import ToolRegistry

    assert not hasattr(ToolRegistry, "cache_read_metadata")
    assert not hasattr(ToolRegistry, "get_read_metadata")
    assert not hasattr(ToolRegistry, "clear_read_cache")
