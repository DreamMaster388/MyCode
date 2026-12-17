"""09 两个安全开关：path_guard 只影响文件工具，kernel_sandbox 只影响 Bash。"""
import pytest

import agents.web.agent_factory as factory
from agents.core.app_config import Config
from agents.security import SecurityState
from agents.web.context import AgentContext


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(factory, "HelloAgentsLLM", lambda *args, **kwargs: object())
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    return ws, outside


def _agent(setup, **security):
    ws, _ = setup
    config = Config(
        trace={"enabled": False},
        security={"mode": "build", **security},
    )
    return factory.build_agent(
        ws,
        context=AgentContext(security=SecurityState("build")),
        config=config,
    )


def test_path_guard_off_allows_outside_read(setup):
    _, outside = setup
    agent = _agent(setup, path_guard={"enabled": False})

    resp = agent.tool_registry.execute_tool("Read", {"path": str(outside)})

    assert resp.status.value == "success"


def test_path_guard_on_denies_outside_read_without_approval(setup):
    _, outside = setup
    agent = _agent(setup)

    resp = agent.tool_registry.execute_tool("Read", {"path": str(outside)})

    assert resp.status.value == "error"
    assert resp.error_info["code"] == "ACCESS_DENIED"


def test_kernel_sandbox_switch_and_backend_reach_bash(setup):
    agent = _agent(
        setup,
        kernel_sandbox={"enabled": False, "backend": "bwrap"},
    )
    bash = agent.tool_registry.get_tool("Bash")

    assert bash._kernel_sandbox is False
    assert bash._sandbox_backend == "bwrap"


def test_path_guard_off_does_not_disable_bash_kernel(setup):
    agent = _agent(setup, path_guard={"enabled": False})
    bash = agent.tool_registry.get_tool("Bash")

    assert bash._kernel_sandbox is True
    assert bash._policy_provider is not None
