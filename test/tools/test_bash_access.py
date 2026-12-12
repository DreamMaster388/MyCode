"""Bash 接入内核沙箱：读写根来自同一策略，开关与 fail-closed。"""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from agents.sandbox import BwrapBackend, LandlockBackend
from agents.security import SecurityState
from agents.tools.builtin.bash_tool import BashTool
from agents.tools.response import ToolStatus

pytestmark = pytest.mark.skipif(
    not LandlockBackend().available(), reason="landlock unavailable"
)


@pytest.fixture
def sandbox():
    home = os.path.expanduser("~")
    if os.path.realpath(home).startswith("/tmp"):
        pytest.skip("HOME under /tmp; cannot pick a non-allowed writable dir")
    base = tempfile.mkdtemp(prefix="bash-sandbox-", dir=home)
    ws = Path(base) / "ws"
    ws.mkdir()
    outside = Path(base) / "outside.txt"
    try:
        yield ws, outside
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _bash(ws, state, **kwargs):
    return BashTool(
        project_root=str(ws),
        policy_provider=lambda: state.policy(str(ws)),
        **kwargs,
    )


def test_build_writes_workspace(sandbox):
    ws, _ = sandbox
    tool = _bash(ws, SecurityState("build"))

    resp = tool.run({"command": f"printf hi > {ws}/a.txt"})

    assert resp.status is ToolStatus.SUCCESS
    assert (ws / "a.txt").read_text() == "hi"


def test_build_denies_outside_write(sandbox):
    ws, outside = sandbox
    tool = _bash(ws, SecurityState("build"))

    resp = tool.run({"command": f"printf hi > {outside}"})

    assert resp.status is ToolStatus.ERROR
    assert "sandbox: file access denied" in resp.text
    assert not outside.exists()


def test_plan_denies_workspace_write(sandbox):
    ws, _ = sandbox
    tool = _bash(ws, SecurityState("plan"))

    resp = tool.run({"command": f"printf hi > {ws}/plan.txt"})

    assert resp.status is ToolStatus.ERROR
    assert not (ws / "plan.txt").exists()


def test_trusted_reads_outside_but_still_denies_outside_write(sandbox):
    ws, outside = sandbox
    outside.write_text("secret", encoding="utf-8")
    tool = _bash(ws, SecurityState("trusted"))

    read_resp = tool.run({"command": f"cat {outside}"})
    write_resp = tool.run({"command": f"printf hi > {outside}.new"})

    assert read_resp.status is ToolStatus.SUCCESS
    assert "secret" in read_resp.text
    assert write_resp.status is ToolStatus.ERROR
    assert not Path(str(outside) + ".new").exists()


def test_kernel_sandbox_off_runs_unwrapped(sandbox):
    ws, outside = sandbox
    tool = _bash(ws, SecurityState("build"), kernel_sandbox=False)

    resp = tool.run({"command": f"printf hi > {outside}"})

    assert resp.status is ToolStatus.SUCCESS
    assert outside.read_text() == "hi"


def test_fail_closed_when_no_backend(monkeypatch, sandbox):
    ws, _ = sandbox
    monkeypatch.setattr(BwrapBackend, "available", lambda self: False)
    monkeypatch.setattr(LandlockBackend, "available", lambda self: False)
    tool = _bash(ws, SecurityState("build"))

    resp = tool.run({"command": "echo hi"})

    assert resp.status is ToolStatus.ERROR
    assert "fail-closed" in resp.text
