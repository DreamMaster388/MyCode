"""CodeAgent 工具与错误事件契约（Seam B）。"""
from agents.agent.code_agent import CodeAgent
from agents.core.config import Config
from agents.core.llm_response import LLMResponse, LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.core.streaming import StreamEventType
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse


class _EchoTool(Tool):
    def __init__(self):
        super().__init__("Echo", "回显参数")
        self.calls = 0

    def run(self, parameters):
        self.calls += 1
        return ToolResponse.success("工具结果")

    def get_parameters(self):
        return []


class _ToolThenAnswerLLM:
    model = "fake-model"

    def __init__(self):
        self._round = 0

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        if self._round == 0:
            self._round += 1
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="先看看")
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[
                    ToolCall(id="call-1", name="Echo", arguments='{"path": "a.txt"}')
                ],
                usage={"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            )
        else:
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                usage={"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
            )

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")


class _BadArgumentsLLM:
    model = "fake-model"

    def __init__(self):
        self._round = 0

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        if self._round == 0:
            self._round += 1
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[ToolCall(id="call-1", name="Echo", arguments="{bad")],
            )
        else:
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
            yield LLMStreamChunk(type=LLMStreamChunkType.DONE)

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")


class _ExplodingLLM:
    model = "fake-model"

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        raise RuntimeError("模型挂了")


def _config() -> Config:
    return Config(
        trace_enabled=False,
        skills_enabled=False,
        subagent_enabled=False,
        todowrite_enabled=False,
        devlog_enabled=False,
    )


def _agent(llm, tool=None):
    registry = ToolRegistry()
    if tool is not None:
        registry.register_tool(tool)
    return CodeAgent(
        name="event-check",
        llm=llm,
        config=_config(),
        tool_registry=registry,
        max_steps=3,
    )


def _of_type(events, event_type):
    return [event for event in events if event.type == event_type]


def test_tool_call_emits_start_before_finish_with_full_payload():
    tool = _EchoTool()
    agent = _agent(_ToolThenAnswerLLM(), tool)

    events = list(agent.stream_run("go"))

    starts = _of_type(events, StreamEventType.TOOL_CALL_START)
    finishes = _of_type(events, StreamEventType.TOOL_CALL_FINISH)
    assert len(starts) == len(finishes) == 1
    assert starts[0].data["tool_call_id"] == "call-1"
    assert starts[0].data["tool_name"] == "Echo"
    assert starts[0].data["args"] == {"path": "a.txt"}
    assert starts[0].data["step"] == 1
    assert finishes[0].data["result"] == "工具结果"
    assert finishes[0].data["step"] == 1
    assert events.index(starts[0]) < events.index(finishes[0])
    assert tool.calls == 1

    tool_messages = [m for m in agent.history_manager.get_history()
                     if m.role == "tool"]
    assert tool_messages[-1].content == "工具结果"


def test_unparsable_arguments_still_form_a_tool_event():
    agent = _agent(_BadArgumentsLLM(), _EchoTool())

    events = list(agent.stream_run("go"))

    starts = _of_type(events, StreamEventType.TOOL_CALL_START)
    finishes = _of_type(events, StreamEventType.TOOL_CALL_FINISH)
    assert len(starts) == len(finishes) == 1
    assert starts[0].data["args"] == {}
    assert "工具参数格式错误" in finishes[0].data["result"]


def test_llm_failure_emits_error_then_finishes_with_error_status():
    agent = _agent(_ExplodingLLM())

    events = list(agent.stream_run("go"))

    errors = _of_type(events, StreamEventType.ERROR)
    assert len(errors) == 1
    assert "模型挂了" in errors[0].data["text"]
    assert events[-1].type == StreamEventType.AGENT_FINISH
    assert events[-1].data["status"] == "error"
