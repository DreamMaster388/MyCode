"""文件工具接入新安全判定：allow / ask(当前拒绝) / deny。"""

import os

import pytest

from agents.security import SecurityState
from agents.tools.builtin import EditTool, GlobTool, GrepTool, ReadTool, WriteTool
from agents.tools.response import ToolStatus


@pytest.fixture
def sandbox(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    return ws, outside


def _provider(state, ws):
    return lambda: state.policy(str(ws))


def _read(ws, state, path):
    return ReadTool(
        project_root=str(ws),
        working_dir=str(ws),
        policy_provider=_provider(state, ws),
    ).run({"path": path})


def _write(ws, state, path, content="x"):
    return WriteTool(
        project_root=str(ws),
        working_dir=str(ws),
        policy_provider=_provider(state, ws),
    ).run({"path": path, "content": content})


def _edit(ws, state, path, old, new):
    return EditTool(
        project_root=str(ws),
        working_dir=str(ws),
        policy_provider=_provider(state, ws),
    ).run({"path": path, "old_string": old, "new_string": new})


def _grep(ws, state, path):
    return GrepTool(
        project_root=str(ws),
        working_dir=str(ws),
        policy_provider=_provider(state, ws),
    ).run({"pattern": "secret", "path": path})


def _glob(ws, state, path):
    return GlobTool(
        project_root=str(ws),
        working_dir=str(ws),
        policy_provider=_provider(state, ws),
    ).run({"pattern": "*.txt", "path": path})


def _denied(resp):
    return (
        resp.status is ToolStatus.ERROR
        and resp.error_info["code"] == "ACCESS_DENIED"
        and "sandbox: file access denied" in resp.text
    )


def test_build_allows_workspace_read_and_write(sandbox):
    ws, _ = sandbox
    state = SecurityState("build")

    assert _write(ws, state, "a.txt", "hello").status is ToolStatus.SUCCESS
    assert _read(ws, state, "a.txt").status is ToolStatus.SUCCESS


def test_build_denies_outside_read_and_write(sandbox):
    ws, outside = sandbox
    state = SecurityState("build")

    assert _denied(_read(ws, state, str(outside / "secret.txt")))
    assert _denied(_write(ws, state, str(outside / "new.txt")))
    assert _denied(_edit(ws, state, str(outside / "secret.txt"), "secret", "x"))


def test_trusted_reads_outside_but_denies_outside_write(sandbox):
    ws, outside = sandbox
    state = SecurityState("trusted")

    assert _read(ws, state, str(outside / "secret.txt")).status is ToolStatus.SUCCESS
    assert _denied(_write(ws, state, str(outside / "new.txt")))


def test_plan_denies_workspace_write(sandbox):
    ws, _ = sandbox
    state = SecurityState("plan")

    assert _denied(_write(ws, state, "a.txt"))


def test_read_grant_allows_outside_read_only(sandbox):
    ws, outside = sandbox
    state = SecurityState("build")
    state.add_read_grant(str(outside))

    assert _read(ws, state, str(outside / "secret.txt")).status is ToolStatus.SUCCESS
    assert _denied(_write(ws, state, str(outside / "new.txt")))


def test_write_grant_allows_outside_write(sandbox):
    ws, outside = sandbox
    state = SecurityState("build")
    state.add_write_grant(str(outside))

    assert _write(ws, state, str(outside / "new.txt")).status is ToolStatus.SUCCESS


@pytest.mark.skipif(os.name == "nt", reason="symlink test is POSIX-only")
def test_symlink_escape_is_denied(sandbox):
    ws, outside = sandbox
    (ws / "link").symlink_to(outside, target_is_directory=True)

    assert _denied(_read(ws, SecurityState("build"), "link/secret.txt"))


def test_grep_and_glob_are_denied_outside(sandbox):
    ws, outside = sandbox

    assert _denied(_grep(ws, SecurityState("build"), str(outside)))
    assert _denied(_glob(ws, SecurityState("build"), str(outside)))
