"""安全两层装配：路径校验与内核沙箱各自开关。"""
from agents.core.app_config import Config
from agents.core.security import build_security
from agents.fs import SandboxMode


def _security(**security):
    return build_security(
        Config(security=security, trace={"enabled": False}),
        "/tmp",
    )


def test_default_security_enables_both_layers():
    security = _security()

    assert security.file_policy.mode is SandboxMode.WORKSPACE_WRITE
    assert security.file_access_guard is security.mode_guard
    assert security.file_policy_provider is not None
    assert security.bash_policy.mode is SandboxMode.WORKSPACE_WRITE
    assert security.bash_policy_provider is not None
    assert security.sandbox_backend == "auto"


def test_path_guard_off_only_disables_file_layer():
    security = _security(path_guard={"enabled": False})

    assert security.file_policy.mode is SandboxMode.DANGER_FULL_ACCESS
    assert security.file_access_guard is None
    assert security.file_policy_provider is None
    assert security.bash_policy.mode is SandboxMode.WORKSPACE_WRITE
    assert security.bash_policy_provider is not None


def test_kernel_sandbox_off_only_disables_bash_layer():
    security = _security(kernel_sandbox={"enabled": False})

    assert security.file_policy.mode is SandboxMode.WORKSPACE_WRITE
    assert security.file_access_guard is security.mode_guard
    assert security.bash_policy.mode is SandboxMode.DANGER_FULL_ACCESS
    assert security.bash_policy_provider is None


def test_both_layers_off():
    security = _security(
        path_guard={"enabled": False},
        kernel_sandbox={"enabled": False},
    )

    assert security.file_policy.mode is SandboxMode.DANGER_FULL_ACCESS
    assert security.bash_policy.mode is SandboxMode.DANGER_FULL_ACCESS
    assert security.file_access_guard is None
    assert security.bash_policy_provider is None


def test_trusted_mode_sets_read_all_default():
    security = _security(mode="trusted")

    assert security.mode_guard.mode.value == "trusted"
    assert security.file_policy.read_all is True
    assert security.bash_policy.read_all is True


def test_path_guard_off_allows_outside_read_through_agent(tmp_path, monkeypatch):
    import agents.web.agent_factory as factory

    monkeypatch.setattr(factory, "HelloAgentsLLM", lambda *args, **kwargs: object())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    agent = factory.build_agent(
        workspace,
        config=Config(
            security={"path_guard": {"enabled": False}},
            trace={"enabled": False},
        ),
    )
    response = agent.tool_registry.execute_tool("Read", {"path": str(outside)})

    assert response.status.value == "success"
    assert "secret" in response.text


def test_path_guard_on_denies_outside_read_without_approval(tmp_path, monkeypatch):
    import agents.web.agent_factory as factory

    monkeypatch.setattr(factory, "HelloAgentsLLM", lambda *args, **kwargs: object())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    agent = factory.build_agent(
        workspace,
        config=Config(trace={"enabled": False}),
    )
    response = agent.tool_registry.execute_tool("Read", {"path": str(outside)})

    assert response.status.value == "error"
    assert response.error_info["code"] == "ACCESS_DENIED"


def test_worker_path_guard_reads_security_config(monkeypatch):
    from types import SimpleNamespace

    from eval import container_runner

    captured = {}

    class FakeSandbox:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def ensure_image(self, pull_timeout=0):
            return SimpleNamespace(ok=False, out="", err="stop")

        def stop(self):
            pass

    monkeypatch.setattr(container_runner, "DockerSandbox", FakeSandbox)
    config = Config(
        security={"path_guard": {"enabled": False}},
        trace={"enabled": False},
    )

    container_runner.run_task(
        config,
        {
            "instance_id": "demo__1",
            "image": "demo:latest",
            "problem_statement": "fix",
        },
    )

    assert captured["path_guard"] is False
