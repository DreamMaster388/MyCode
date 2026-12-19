"""Recall 装配回到调用方工厂。

上下文组件工厂不再产出 Recall；调用方按召回开关注册普通工具，
先建共享历史管理器，再注册工具，最后构造 Agent。
"""

from agents.agent.code_agent import CodeAgent
from agents.context.history import HistoryManager
from agents.core.app_config import Config
from agents.core.llm_response import ToolCall
from agents.core.message import Message
from agents.tools.builtin.recall_tool import RecallTool
from agents.tools.registry import ToolRegistry
from agents.tools.runtime import ToolRuntime


def _build(recall: bool):
    """调用方的小工厂：按开关注册 Recall，共享同一份历史管理器。"""
    config = Config(
        context={"recall": {"enabled": recall}},
        trace={"enabled": False},
    )
    history = HistoryManager()
    registry = ToolRegistry()
    if config.context.recall.enabled:
        registry.register_tool(RecallTool(history))
    agent = CodeAgent(
        name="A",
        llm=object(),
        tool_runtime=ToolRuntime(registry),
        history_manager=history,
        config=config,
        max_steps=1,
    )
    return agent, registry


def _schema_names(registry: ToolRegistry) -> list[str]:
    return [schema["function"]["name"] for schema in ToolRuntime(registry).tool_schemas()]


def test_agent_does_not_register_recall_itself():
    registry = ToolRegistry()
    CodeAgent(
        name="A",
        llm=object(),
        tool_runtime=ToolRuntime(registry),
        config=Config(
            context={"recall": {"enabled": True}},
            trace={"enabled": False},
        ),
        max_steps=1,
    )

    assert registry.get_tool("Recall") is None


def test_caller_factory_registers_recall_when_switch_on():
    _agent, registry = _build(True)

    assert "Recall" in _schema_names(registry)


def test_caller_factory_does_not_register_recall_when_switch_off():
    _agent, registry = _build(False)

    assert registry.get_tool("Recall") is None
    assert "Recall" not in _schema_names(registry)


def test_registered_recall_reads_shared_agent_history():
    agent, registry = _build(True)
    agent.add_message(Message("原始工具输出", "tool", tool_call_id="c1"))

    result = ToolRuntime(registry).run_tool_call(
        ToolCall(id="c1", name="Recall", arguments='{"id":0}')
    )

    assert result.status.value == "success"
    assert "原始工具输出" in result.model_text
