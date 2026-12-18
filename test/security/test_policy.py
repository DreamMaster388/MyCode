"""新安全核心：preset 映射、单一判定与 grant 行为。"""

import os

import pytest

from agents.security import SecurityState, Verdict, decide, grant_root


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def outside(tmp_path):
    out = tmp_path / "outside"
    out.mkdir()
    (out / "secret.txt").write_text("secret", encoding="utf-8")
    return out


def _policy(state, workspace):
    return state.policy(str(workspace))


# ---------------- 三档 preset ----------------


def test_inside_workspace_allowed_for_read_and_write(workspace):
    policy = _policy(SecurityState("build"), workspace)

    assert decide(policy, "read", "a.txt") is Verdict.ALLOW
    assert decide(policy, "write", "a.txt") is Verdict.ALLOW


def test_plan_denies_write_and_asks_for_outside_read(workspace, outside):
    policy = _policy(SecurityState("plan"), workspace)

    assert decide(policy, "write", "a.txt") is Verdict.DENY
    assert decide(policy, "read", str(outside / "secret.txt")) is Verdict.ASK
    assert policy.write_roots == ()


def test_build_asks_outside_for_read_and_write(workspace, outside):
    policy = _policy(SecurityState("build"), workspace)

    assert decide(policy, "read", str(outside / "secret.txt")) is Verdict.ASK
    assert decide(policy, "write", str(outside / "new.txt")) is Verdict.ASK


def test_trusted_reads_all_but_denies_outside_write(workspace, outside):
    policy = _policy(SecurityState("trusted"), workspace)

    assert decide(policy, "read", str(outside / "secret.txt")) is Verdict.ALLOW
    assert decide(policy, "write", str(outside / "new.txt")) is Verdict.DENY


# ---------------- grant ----------------


def test_read_grant_allows_outside_read_only(workspace, outside):
    state = SecurityState("build")
    state.add_read_grant(str(outside))

    policy = _policy(state, workspace)
    assert decide(policy, "read", str(outside / "secret.txt")) is Verdict.ALLOW
    assert decide(policy, "write", str(outside / "new.txt")) is Verdict.ASK


def test_write_grant_allows_outside_write(workspace, outside):
    state = SecurityState("build")
    state.add_write_grant(str(outside))

    policy = _policy(state, workspace)
    assert decide(policy, "write", str(outside / "new.txt")) is Verdict.ALLOW


def test_switching_preset_keeps_grants(workspace, outside):
    state = SecurityState("build")
    state.add_read_grant(str(outside))
    state.add_write_grant(str(outside))

    state.set_preset("plan")
    policy = _policy(state, workspace)

    assert decide(policy, "read", str(outside / "secret.txt")) is Verdict.ALLOW
    assert decide(policy, "write", str(outside / "new.txt")) is Verdict.DENY
    assert grant_root(str(outside / "secret.txt")) == os.path.realpath(str(outside))


# ---------------- 路径身份 ----------------


@pytest.mark.skipif(os.name == "nt", reason="symlink test is POSIX-only")
def test_symlink_escape_is_outside_workspace(workspace, outside):
    (workspace / "link").symlink_to(outside, target_is_directory=True)
    policy = _policy(SecurityState("build"), workspace)

    assert decide(policy, "read", "link/secret.txt") is Verdict.ASK


def test_dotdot_escape_is_outside_workspace(workspace, outside):
    policy = _policy(SecurityState("build"), workspace)

    assert decide(policy, "read", "../outside/secret.txt") is Verdict.ASK


def test_nonexistent_write_target_uses_real_path(workspace, outside):
    policy = _policy(SecurityState("build"), workspace)

    assert decide(policy, "write", "../outside/new.txt") is Verdict.ASK


def test_grant_root_uses_parent_directory_for_files(outside):
    target = outside / "secret.txt"

    assert grant_root(str(target)) == os.path.realpath(str(outside))
