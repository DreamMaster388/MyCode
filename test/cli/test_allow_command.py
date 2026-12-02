"""`/allow` 批准目录命令的单元测试：命令通过返回值输出。"""
import pytest

from agents.cli.builtin import AllowCommand
from agents.cli.registry import CommandRegistry
from agents.core.mode import AgentMode, ModeGuard
from agents.fs import (
    SandboxMode,
    build_policy,
    readable_roots,
    writable_roots,
)
from agents.tools.builtin import BashTool


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    return ws, outside


def _guard(ws):
    return ModeGuard(AgentMode.BUILD, project_root=str(ws))


def _bash(ws, guard):
    return BashTool(
        project_root=str(ws),
        policy=build_policy(SandboxMode.WORKSPACE_WRITE, str(ws)),
        policy_provider=guard.sandbox_policy,
    )


def test_allow_read_adds_root_and_updates_policy(workspace):
    ws, outside = workspace
    guard = _guard(ws)

    output = AllowCommand().execute_command(f"/allow read {outside}", guard)

    assert "已批准可读目录" in output
    assert {root.target_key for root in guard.approved_read_roots} == {
        str(outside.resolve())
    }
    assert {root.target_key for root in readable_roots(guard.sandbox_policy())} >= {
        str(outside.resolve())
    }
    # bash 通过同一个 policy_provider 立即读到新根。
    assert {root.target_key for root in readable_roots(_bash(ws, guard)._current_policy())} >= {
        str(outside.resolve())
    }


def test_allow_write_relative_path_adds_root(workspace):
    ws, _ = workspace
    approved = ws / "data"
    approved.mkdir()
    guard = _guard(ws)

    output = AllowCommand().execute_command("/allow write data", guard)

    assert "已批准可写目录" in output
    assert {root.target_key for root in guard.approved_write_roots} == {
        str(approved.resolve())
    }
    assert {root.target_key for root in writable_roots(guard.sandbox_policy())} >= {
        str(approved.resolve())
    }
    assert {root.target_key for root in writable_roots(_bash(ws, guard)._current_policy())} >= {
        str(approved.resolve())
    }


def test_allow_lists_read_and_write_roots(workspace):
    ws, outside = workspace
    guard = _guard(ws)
    guard.add_read_root(str(outside))
    guard.add_write_root(str(outside))

    output = AllowCommand().execute_command("/allow", guard)

    assert "可读批准目录:" in output
    assert "可写批准目录:" in output
    assert str(outside) in output

    assert str(outside) in AllowCommand().execute_command("/allow list", guard)


def test_allow_remove_read_and_write(workspace):
    ws, outside = workspace
    guard = _guard(ws)
    guard.add_read_root(str(outside))
    guard.add_write_root(str(outside))
    cmd = AllowCommand()

    output = cmd.execute_command(f"/allow remove read {outside}", guard)
    assert guard.approved_read_roots == set()
    assert "已移除可读批准目录" in output

    output = cmd.execute_command(f"/allow remove write {outside}", guard)
    assert guard.approved_write_roots == set()
    assert "已移除可写批准目录" in output


def test_allow_add_is_deduped(workspace):
    ws, outside = workspace
    guard = _guard(ws)
    cmd = AllowCommand()

    cmd.execute_command(f"/allow read {outside}", guard)
    output = cmd.execute_command(f"/allow read {outside}", guard)

    assert len(guard.approved_read_roots) == 1
    assert "已在可读批准列表中" in output


def test_allow_rejects_missing_or_non_directory(workspace):
    ws, outside = workspace
    guard = _guard(ws)
    file_path = ws / "a.txt"
    file_path.write_text("x", encoding="utf-8")
    cmd = AllowCommand()

    assert "用法:" in cmd.execute_command("/allow read", guard)
    assert "目录不存在或不是目录" in cmd.execute_command(
        f"/allow read {file_path}", guard
    )
    assert "目录不存在或不是目录" in cmd.execute_command(
        f"/allow read {ws / 'missing'}", guard
    )
    assert "用法:" in cmd.execute_command("/allow nope", guard)
    assert "用法:" in cmd.execute_command("/allow remove write", guard)
    assert guard.approved_read_roots == set()
    assert guard.approved_write_roots == set()


def test_allow_remove_handles_bad_path(workspace):
    ws, _ = workspace
    guard = _guard(ws)
    parent_file = ws / "file"
    parent_file.write_text("x", encoding="utf-8")

    output = AllowCommand().execute_command(
        f"/allow remove read {parent_file / 'child'}", guard
    )

    assert "无法解析路径" in output


def test_registry_preserves_path_case_and_accepts_upper_command(workspace):
    ws, _ = workspace
    target = ws / "DataWithCaps"
    target.mkdir()
    guard = _guard(ws)
    registry = CommandRegistry()
    registry.register(AllowCommand())

    output = registry.check_command(f"/ALLOW read {target}", guard)

    assert output is not None
    assert {root.target_key for root in guard.approved_read_roots} == {
        str(target.resolve())
    }
    assert "已批准可读目录" in output


def test_registry_returns_none_for_non_command_and_text_for_unknown():
    guard = _guard(".")
    registry = CommandRegistry()
    registry.register(AllowCommand())

    assert registry.check_command("普通消息", guard) is None
    assert registry.check_command("/unknown", guard) == "未知命令"
