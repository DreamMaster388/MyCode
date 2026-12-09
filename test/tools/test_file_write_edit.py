"""写工具与编辑工具的落盘、保真与路径串行化测试。

Seam 只取工具公开调用边界（run）。
"""
import threading

import pytest

from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import EditTool, ReadTool, WriteTool
from agents.tools.response import ToolStatus

_BOM = b"\xef\xbb\xbf"


@pytest.fixture
def sandbox(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    return ws, outside


def _policy(ws):
    return build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))


def _write(ws, path, content):
    return WriteTool(project_root=str(ws), policy=_policy(ws)).run(
        {"path": path, "content": content}
    )


def _edit(ws, path, old, new):
    return EditTool(project_root=str(ws), policy=_policy(ws)).run(
        {"path": path, "old_string": old, "new_string": new}
    )


# ---------------- 落盘 ----------------

def test_write_creates_missing_parent(sandbox):
    ws, _ = sandbox

    resp = _write(ws, "deep/nested/a.txt", "hi")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "deep/nested/a.txt").read_bytes() == b"hi"


def test_write_leaves_no_temp_file(sandbox):
    ws, _ = sandbox

    _write(ws, "a.txt", "one")
    _write(ws, "a.txt", "two")

    assert sorted(p.name for p in ws.iterdir()) == ["a.txt"]


def test_write_makes_no_backup(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"old")

    resp = _write(ws, "a.txt", "new")

    assert resp.status is ToolStatus.SUCCESS
    assert "backup_path" not in resp.data
    assert not (ws / ".backups").exists()


def test_write_ignores_mtime_parameter(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"old")

    resp = WriteTool(project_root=str(ws), policy=_policy(ws)).run(
        {"path": "a.txt", "content": "new", "file_mtime_ms": 1}
    )

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_bytes() == b"new"


# ---------------- 文本保真 ----------------

def test_write_preserves_existing_bom(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(_BOM + b"old\n")

    resp = _write(ws, "a.txt", "new\n")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_bytes() == _BOM + b"new\n"


def test_write_does_not_add_bom(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"old\n")

    _write(ws, "a.txt", "new\n")

    assert (ws / "a.txt").read_bytes() == b"new\n"


def test_write_keeps_lf_when_file_is_crlf(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"old\r\n")

    _write(ws, "a.txt", "new\n")

    assert (ws / "a.txt").read_bytes() == b"new\n"


def test_write_rejects_non_utf8_target(sandbox):
    ws, _ = sandbox
    original = "中文\n".encode("gbk")
    (ws / "gbk.txt").write_bytes(original)

    resp = _write(ws, "gbk.txt", "new\n")

    assert resp.status is ToolStatus.ERROR
    assert resp.error_info["code"] == "BINARY_FILE"
    assert (ws / "gbk.txt").read_bytes() == original


# ---------------- 并发 ----------------

def test_concurrent_writes_do_not_interleave(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"seed")
    payloads = {ch: (ch * 20000) for ch in ("A", "B", "C")}
    errors = []

    def worker(ch):
        tool = WriteTool(project_root=str(ws), policy=_policy(ws))
        for _ in range(15):
            resp = tool.run({"path": "a.txt", "content": payloads[ch]})
            if resp.status is not ToolStatus.SUCCESS:
                errors.append(resp.text)

    threads = [threading.Thread(target=worker, args=(ch,)) for ch in payloads]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert (ws / "a.txt").read_bytes().decode() in payloads.values()


def test_read_never_sees_partial_write(sandbox):
    """读与写共用路径锁：读到的只能是写入前或写入后的完整内容。"""
    ws, _ = sandbox
    complete = "W" * 200_000
    (ws / "a.txt").write_bytes(b"seed")
    bad_reads = []
    errors = []
    stop = threading.Event()

    def reader():
        tool = ReadTool(project_root=str(ws), policy=_policy(ws))
        while not stop.is_set():
            resp = tool.run({"path": "a.txt"})
            if resp.status is not ToolStatus.SUCCESS:
                errors.append(resp.text)
                continue
            if resp.data["content"] not in ("seed", complete):
                bad_reads.append(len(resp.data["content"]))

    def writer():
        tool = WriteTool(project_root=str(ws), policy=_policy(ws))
        for _ in range(20):
            resp = tool.run({"path": "a.txt", "content": complete})
            if resp.status is not ToolStatus.SUCCESS:
                errors.append(resp.text)

    thread = threading.Thread(target=reader)
    thread.start()
    writer()
    stop.set()
    thread.join()

    assert errors == []
    assert bad_reads == []


# ---------------- 授权不回归 ----------------

def test_write_outside_denied(sandbox):
    ws, outside = sandbox

    resp = _write(ws, str(outside / "x.txt"), "hi")

    assert resp.status is ToolStatus.ERROR
    assert resp.error_info["code"] == "ACCESS_DENIED"
    assert not (outside / "x.txt").exists()


# ---------------- 编辑工具的保真 ----------------

def test_edit_single_line_in_crlf_file(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")

    resp = _edit(ws, "a.txt", "two", "TWO")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_bytes() == b"one\r\nTWO\r\nthree\r\n"


def test_edit_restores_bom(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(_BOM + b"one\ntwo\n")

    resp = _edit(ws, "a.txt", "two", "TWO")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_bytes() == _BOM + b"one\nTWO\n"


def test_edit_accepts_lf_old_string_in_crlf_file(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"a\r\nb\r\nc\r\n")

    resp = _edit(ws, "a.txt", "a\nb", "a\nB")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_bytes() == b"a\r\nB\r\nc\r\n"


def test_edit_rejects_non_utf8(sandbox):
    ws, _ = sandbox
    original = "中文\n".encode("gbk")
    (ws / "gbk.txt").write_bytes(original)

    resp = _edit(ws, "gbk.txt", "a", "b")

    assert resp.status is ToolStatus.ERROR
    assert resp.error_info["code"] == "BINARY_FILE"
    assert (ws / "gbk.txt").read_bytes() == original


def test_edit_reports_match_count(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"x\nx\n")

    resp = _edit(ws, "a.txt", "x", "y")

    assert resp.status is ToolStatus.ERROR
    assert "2" in resp.error_info["message"]
    assert (ws / "a.txt").read_bytes() == b"x\nx\n"


def test_edit_empty_old_string_creates_missing_file(sandbox):
    ws, _ = sandbox

    resp = _edit(ws, "new.txt", "", "hello\n")

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "new.txt").read_bytes() == b"hello\n"


def test_edit_empty_old_string_on_existing_file_errors(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"keep\n")

    resp = _edit(ws, "a.txt", "", "hello\n")

    assert resp.status is ToolStatus.ERROR
    assert (ws / "a.txt").read_bytes() == b"keep\n"


def test_edit_and_write_do_not_interleave(sandbox):
    ws, _ = sandbox
    (ws / "a.txt").write_bytes(b"x" * 100)

    def writer():
        tool = WriteTool(project_root=str(ws), policy=_policy(ws))
        for _ in range(15):
            tool.run({"path": "a.txt", "content": "W" * 20000})

    def editor():
        tool = EditTool(project_root=str(ws), policy=_policy(ws))
        for _ in range(15):
            tool.run({"path": "a.txt", "old_string": "W" * 20000, "new_string": "E" * 20000})

    threads = [threading.Thread(target=writer), threading.Thread(target=editor)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    final = (ws / "a.txt").read_bytes().decode()
    assert final in ({"W" * 20000, "E" * 20000, "x" * 100})
