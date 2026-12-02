"""`/mode` 命令：通过返回值输出并给出成功确认。"""
from agents.cli.builtin import ModeCommand
from agents.core.mode import AgentMode, ModeGuard


def test_mode_switch_returns_confirmation_and_changes_mode():
    guard = ModeGuard(AgentMode.BUILD)
    cmd = ModeCommand()

    output = cmd.execute_command("/mode plan", guard)

    assert guard.mode is AgentMode.PLAN
    assert "plan" in output
    assert output.strip()


def test_mode_supports_build_trusted_and_case_insensitive_name():
    guard = ModeGuard(AgentMode.PLAN)
    cmd = ModeCommand()

    assert "build" in cmd.execute_command("/MODE build", guard)
    assert guard.mode is AgentMode.BUILD

    assert "trusted" in cmd.execute_command("/mode trusted", guard)
    assert guard.mode is AgentMode.TRUSTED


def test_mode_rejects_missing_or_unknown_argument():
    guard = ModeGuard(AgentMode.BUILD)
    cmd = ModeCommand()

    assert "未知的参数" in cmd.execute_command("/mode", guard)
    assert "未知的参数" in cmd.execute_command("/mode nope", guard)
    assert guard.mode is AgentMode.BUILD
