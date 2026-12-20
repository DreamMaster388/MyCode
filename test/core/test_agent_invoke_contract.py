"""收尾通道改用统一非流式入口（Seam B）。"""

from __future__ import annotations

from helpers import make_agent, stream_chunks

from agents.core.llm_response import LLMResponse, ToolCall
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


class _EchoTool(Tool):
    def __init__(self):
        super().__init__("Echo", "回显")

    def run(self, parameters):
        return ToolResponse.success("ok")

    def get_parameters(self):
        return []


class _RecordingLLM:
    """流式仍走旧入口；收尾记录 invoke 的入参。"""

    model = "fake-model"

    def __init__(self, *, invoke_error=None):
        self.invoke_error = invoke_error
        self.invoke_calls: list[dict] = []

    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        yield from stream_chunks(
            tool_calls=[ToolCall(id="c1", name="Echo", arguments="{}")],
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            model=self.model,
        )

    def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
        self.invoke_calls.append({"tools": tools, "tool_choice": tool_choice})
        if self.invoke_error is not None:
            raise self.invoke_error
        return LLMResponse(content="收尾结论", model=self.model, usage={})


def _agent(llm, tools=True, **kwargs):
    registry = ToolRegistry()
    if tools:
        registry.register_tool(_EchoTool())
    return make_agent(llm, tool_runtime=ToolRuntime(registry), **kwargs)


def test_conclude_main_channel_invokes_with_tools_and_none_choice():
    llm = _RecordingLLM()

    result = _agent(llm, max_steps=1).run("做点事")

    assert result.final_text == "收尾结论"
    assert len(llm.invoke_calls) == 1
    call = llm.invoke_calls[0]
    assert call["tool_choice"] == "none"
    assert [s["function"]["name"] for s in call["tools"]] == ["Echo"]


def test_conclude_falls_back_to_invoke_without_tools():
    class _FallbackLLM(_RecordingLLM):
        def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
            self.invoke_calls.append({"tools": tools, "tool_choice": tool_choice})
            if tools:
                raise RuntimeError("不支持 tool_choice none")
            return LLMResponse(content="降级结论", model=self.model, usage={})

    llm = _FallbackLLM()

    result = _agent(llm, max_steps=1).run("做点事")

    assert result.final_text == "降级结论"
    assert len(llm.invoke_calls) == 2
    assert llm.invoke_calls[0]["tools"] is not None
    assert llm.invoke_calls[1]["tools"] is None
