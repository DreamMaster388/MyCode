"""四个评测臂 YAML 自包含、提示词全文可用。"""
from pathlib import Path

from agents.core.app_config import load_config
from eval import container_runner

ARMS = Path("configs/arms")


def _load(name):
    return load_config(ARMS / f"{name}.yaml", role="worker")


def test_all_arms_load_as_worker_config():
    for name in ("full", "naive", "bash-only", "guard-off"):
        config = _load(name)
        assert config.agent.max_steps == 50
        assert config.worker.container.network == "none"
        assert config.worker.container.pull_timeout == 7200


def test_full_arm_has_all_tools_context_and_recall():
    config = _load("full")

    assert all(
        getattr(config.tools, name).enabled
        for name in ("Read", "Write", "Edit", "Bash", "Grep", "Glob")
    )
    assert config.context.truncation.enabled is True
    assert config.context.summary.enabled is True
    assert config.context.recall.enabled is True
    assert config.security.path_guard.enabled is True
    assert "Context recall:" in config.agent.prompt


def test_naive_arm_disables_context_and_recall_prompt():
    config = _load("naive")

    assert config.context.truncation.enabled is False
    assert config.context.summary.enabled is False
    assert config.context.recall.enabled is False
    assert "Context recall:" not in config.agent.prompt


def test_bash_only_arm_exposes_only_bash():
    config = _load("bash-only")

    assert config.tools.Bash.enabled is True
    assert config.tools.Read.enabled is False
    assert config.tools.Write.enabled is False
    assert "Use the Bash tool for everything" in config.agent.prompt


def test_guard_off_arm_disables_path_guard_only():
    config = _load("guard-off")

    assert config.security.path_guard.enabled is False
    assert config.security.kernel_sandbox.enabled is True


def test_arm_builds_worker_agent_with_expected_tools(monkeypatch):
    monkeypatch.setattr(container_runner, "build_llm", lambda config: object())
    config = _load("bash-only")

    agent = container_runner.build_worker_agent(config, object())

    names = {tool.name for tool in agent.tool_registry.get_all_tools()}
    assert names == {"Bash", "Recall"}
    assert agent.system_prompt == config.agent.prompt
    assert agent.max_steps == 50
