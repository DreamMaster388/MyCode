"""Web agent 从统一配置读取工具、提示词与运行上限。"""
import agents.web.agent_factory as factory
from agents.core.app_config import Config
from agents.web.context import AgentContext
from agents.tools.base import Tool
from agents.tools.response import ToolResponse


def _build(tmp_path, monkeypatch, **overrides):
    monkeypatch.setattr(factory, "HelloAgentsLLM", lambda *args, **kwargs: object())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = Config(trace={"enabled": False}, **overrides)
    return factory.build_agent(workspace, config=config)


def test_tools_come_from_config(tmp_path, monkeypatch):
    agent = _build(
        tmp_path,
        monkeypatch,
        tools={"Read": {"enabled": False}, "AskUser": {"enabled": False}},
    )

    names = {tool.name for tool in agent.tool_registry.get_all_tools()}
    assert "Read" not in names
    assert "Write" in names
    assert "Bash" in names
    assert "AskUser" not in names


def test_prompt_and_limits_come_from_config(tmp_path, monkeypatch):
    agent = _build(
        tmp_path,
        monkeypatch,
        agent={"prompt": "CUSTOM", "max_steps": 7, "max_run_tokens": 123},
    )

    assert agent.system_prompt == "CUSTOM"
    assert agent.max_steps == 7
    assert agent.max_run_tokens == 123


class _AskTool(Tool):
    def __init__(self):
        super().__init__("AskUser", "")

    def run(self, parameters):
        return ToolResponse.success("")

    def get_parameters(self):
        return []


def test_ask_user_registered_only_when_enabled(tmp_path, monkeypatch):
    ask_tool = _AskTool()

    monkeypatch.setattr(factory, "HelloAgentsLLM", lambda *args, **kwargs: object())
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    disabled = factory.build_agent(
        workspace,
        context=AgentContext(ask_tool=ask_tool),
        config=Config(
            trace={"enabled": False},
            tools={"AskUser": {"enabled": False}},
        ),
    )
    enabled = factory.build_agent(
        workspace,
        context=AgentContext(ask_tool=ask_tool),
        config=Config(
            trace={"enabled": False},
            tools={"AskUser": {"enabled": True}},
        ),
    )

    assert disabled.tool_registry.get_tool("AskUser") is None
    assert enabled.tool_registry.get_tool("AskUser") is not None


def test_llm_settings_come_from_config(tmp_path, monkeypatch):
    captured = {}

    class RecordingLLM:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(factory, "HelloAgentsLLM", RecordingLLM)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = Config(
        trace={"enabled": False},
        llm={
            "model": "custom-model",
            "base_url": "https://example.test",
            "temperature": 0.3,
            "max_tokens": 123,
            "timeout": 9,
            "retry": {"max_retries": 1},
        },
        tools={"AskUser": {"enabled": False}},
    )

    factory.build_agent(workspace, config=config)

    assert captured["model"] == "custom-model"
    assert captured["base_url"] == "https://example.test"
    assert captured["temperature"] == 0.3
    assert captured["max_tokens"] == 123
    assert captured["time_out"] == 9
    assert captured["retry_config"].max_retries == 1
