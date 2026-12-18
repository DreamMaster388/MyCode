"""Agent 层工具调用入口返回结构化调用结果（Seam B）。"""

from typing import Any

from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.core.message import Message
from agents.tools.base import Tool, ToolParameter
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse, ToolStatus
from agents.tools.result import ToolCallFailure, ToolCallResult


class _EchoTool(Tool):
    def __init__(self):
        super().__init__("Echo", "回显参数")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return ToolResponse.success("工具结果")

    def get_parameters(self) -> list[ToolParameter]:
        return []


class _PlainLLM:
    model = "fake-model"

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        yield LLMStreamChunk(type=LLMStreamChunkType.DONE)

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")


def _agent(registry: ToolRegistry | None) -> CodeAgent:
    return CodeAgent(
        name="call-result-check",
        llm=_PlainLLM(),
        config=Config(trace={"enabled": False}),
        tool_registry=registry,
        max_steps=2,
    )


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register_tool(_EchoTool())
    return registry


def test_known_tool_yields_success_call_result():
    result = _agent(_registry())._execute_tool_call("Echo", {})

    assert isinstance(result, ToolCallResult)
    assert result.status is ToolStatus.SUCCESS
    assert result.model_text == "工具结果"
    assert result.failure is None


def test_unknown_tool_failure_is_identified_structurally():
    result = _agent(_registry())._execute_tool_call("Missing", {})

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.UNKNOWN_TOOL


def test_missing_registry_failure_is_identified_structurally():
    result = _agent(None)._execute_tool_call("Echo", {})

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.NO_REGISTRY


def test_tool_internal_error_is_reported_as_tool_error():
    class _BoomTool(Tool):
        def __init__(self):
            super().__init__("Echo", "内部报错")

        def run(self, parameters: dict[str, Any]) -> ToolResponse:
            return ToolResponse.error(code="INVALID_PARAM", message="参数不对")

        def get_parameters(self) -> list[ToolParameter]:
            return []

    registry = ToolRegistry()
    registry.register_tool(_BoomTool())

    result = _agent(registry)._execute_tool_call("Echo", {})

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.TOOL_ERROR
    assert result.model_text == "❌ 错误 [INVALID_PARAM]: 参数不对"


def test_tool_exception_is_reported_as_execution_error():
    class _RaisingTool(Tool):
        def __init__(self):
            super().__init__("Echo", "抛异常")

        def run(self, parameters: dict[str, Any]) -> ToolResponse:
            raise RuntimeError("boom")

        def get_parameters(self) -> list[ToolParameter]:
            return []

    registry = ToolRegistry()
    registry.register_tool(_RaisingTool())

    result = _agent(registry)._execute_tool_call("Echo", {})

    assert result.status is ToolStatus.ERROR
    assert result.failure is not None
    assert "boom" in result.model_text


def test_history_keeps_the_rendered_text_of_tool_result():
    tool = _EchoTool()

    class _OneCallLLM(_PlainLLM):
        def __init__(self):
            self._round = 0

        def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
            if self._round == 0:
                self._round += 1
                yield LLMStreamChunk(
                    type=LLMStreamChunkType.DONE,
                    tool_calls=[ToolCall(id="c1", name="Echo", arguments="{}")],
                )
            else:
                yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
                yield LLMStreamChunk(type=LLMStreamChunkType.DONE)

    registry = ToolRegistry()
    registry.register_tool(tool)
    agent = CodeAgent(
        name="call-result-check",
        llm=_OneCallLLM(),
        config=Config(trace={"enabled": False}),
        tool_registry=registry,
        max_steps=2,
    )

    list(agent.stream_run("go"))

    tool_messages = [m for m in agent.history_manager.get_history() if m.role == "tool"]
    assert tool_messages and tool_messages[-1].content == "工具结果"
    assert isinstance(tool_messages[-1], Message)
