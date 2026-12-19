"""主循环把工具调用结果渲染进历史 tool 消息（Seam B）。"""

from typing import Any

from helpers import make_agent, make_config, make_context_builder

from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.core.message import Message
from agents.tools.base import Tool, ToolParameter
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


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
    agent = make_agent(
        _OneCallLLM(),
        name="call-result-check",
        context_builder=make_context_builder(config=make_config()),
        tool_runtime=ToolRuntime(registry),
        max_steps=2,
    )

    list(agent.stream_run("go"))

    tool_messages = [m for m in agent.context_builder.history.get_history() if m.role == "tool"]
    assert tool_messages and tool_messages[-1].content == "工具结果"
    assert isinstance(tool_messages[-1], Message)
