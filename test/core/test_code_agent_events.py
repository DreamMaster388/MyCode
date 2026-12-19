"""CodeAgent 工具与错误事件契约（Seam B）。"""

from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.core.streaming import StreamEventType
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse, ToolStatus
from agents.tools.result import ToolCallFailure
from agents.tools.runtime import ToolRuntime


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
                tool_calls=[ToolCall(id="call-1", name="Echo", arguments='{"path": "a.txt"}')],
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
        trace={"enabled": False},
    )


def _agent(llm, tool=None):
    registry = ToolRegistry()
    if tool is not None:
        registry.register_tool(tool)
    return CodeAgent(
        name="event-check",
        llm=llm,
        config=_config(),
        tool_runtime=ToolRuntime(registry),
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
    assert starts[0].data["args"] == '{"path": "a.txt"}'
    assert starts[0].data["step"] == 1
    finish = finishes[0].data
    assert finish["result"].model_text == "工具结果"
    assert finish["result"].status is ToolStatus.SUCCESS
    assert finish["result"].failure is None
    assert finish["tool_call_id"] == "call-1"
    assert finish["tool_name"] == "Echo"
    assert finish["step"] == 1
    assert "args" not in finish
    assert events.index(starts[0]) < events.index(finishes[0])
    assert tool.calls == 1

    tool_messages = [m for m in agent.history_manager.get_history() if m.role == "tool"]
    assert tool_messages[-1].content == "工具结果"


def test_unparsable_arguments_still_form_a_tool_event():
    agent = _agent(_BadArgumentsLLM(), _EchoTool())

    events = list(agent.stream_run("go"))

    starts = _of_type(events, StreamEventType.TOOL_CALL_START)
    finishes = _of_type(events, StreamEventType.TOOL_CALL_FINISH)
    assert len(starts) == len(finishes) == 1
    assert starts[0].data["args"] == "{bad"
    finish_result = finishes[0].data["result"]
    assert "工具参数格式错误" in finish_result.model_text
    assert finish_result.status is ToolStatus.ERROR
    assert finish_result.failure is ToolCallFailure.INVALID_ARGUMENTS


class _PartialTool(Tool):
    def __init__(self):
        super().__init__("Echo", "部分成功")
        self.calls = 0

    def run(self, parameters):
        self.calls += 1
        return ToolResponse.partial("截断了")

    def get_parameters(self):
        return []


class _FailingTool(Tool):
    def __init__(self):
        super().__init__("Echo", "返回错误响应")
        self.calls = 0

    def run(self, parameters):
        self.calls += 1
        return ToolResponse.error(code="INVALID_PARAM", message="参数不对")

    def get_parameters(self):
        return []


class _TraceRecorder:
    def __init__(self):
        self.events = []

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))

    def finalize(self):
        pass


class _OneCallLLM:
    model = "fake-model"

    def __init__(self, tool_name: str = "Echo"):
        self._round = 0
        self._tool_name = tool_name

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        if self._round == 0:
            self._round += 1
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[
                    ToolCall(id="call-1", name=self._tool_name, arguments='{"path": "a.txt"}')
                ],
            )
        else:
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
            yield LLMStreamChunk(type=LLMStreamChunkType.DONE)


def _render_three_places(llm, tool=None, registry_tools=()):
    """跑一次主循环，返回（完成事件的结构化结果, 历史 tool 消息文本, Trace 工具结果文本）。"""
    registry = ToolRegistry()
    if tool is not None:
        registry.register_tool(tool)
    for extra in registry_tools:
        registry.register_tool(extra)
    agent = CodeAgent(
        name="event-check",
        llm=llm,
        config=_config(),
        tool_runtime=ToolRuntime(registry),
        max_steps=2,
    )
    recorder = _TraceRecorder()
    agent.trace_logger = recorder

    events = list(agent.stream_run("go"))

    finishes = _of_type(events, StreamEventType.TOOL_CALL_FINISH)
    tool_messages = [m for m in agent.history_manager.get_history() if m.role == "tool"]
    trace = [payload for name, payload, _ in recorder.events if name == "tool_result"]
    return finishes[0].data["result"], tool_messages[-1].content, trace[-1]["result"]


def test_three_consumers_share_identical_text_on_success():
    result, history_text, trace_text = _render_three_places(_OneCallLLM(), _EchoTool())

    assert (result.model_text, history_text, trace_text) == ("工具结果",) * 3
    assert result.status is ToolStatus.SUCCESS
    assert result.failure is None


def test_three_consumers_share_identical_text_on_partial():
    result, history_text, trace_text = _render_three_places(_OneCallLLM(), _PartialTool())

    assert (result.model_text, history_text, trace_text) == ("⚠️ 部分成功: 截断了",) * 3
    assert result.status is ToolStatus.PARTIAL
    assert result.failure is None


def test_three_consumers_share_identical_text_on_tool_error():
    result, history_text, trace_text = _render_three_places(_OneCallLLM(), _FailingTool())

    assert (result.model_text, history_text, trace_text) == (
        "❌ 错误 [INVALID_PARAM]: 参数不对",
    ) * 3
    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.TOOL_ERROR


def test_three_consumers_share_identical_text_on_unknown_tool():
    result, history_text, trace_text = _render_three_places(_OneCallLLM("Missing"), _EchoTool())

    assert (result.model_text, history_text, trace_text) == ("❌ 错误：未找到工具 'Missing'",) * 3
    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.UNKNOWN_TOOL


def test_three_consumers_share_identical_text_on_unparsable_arguments():
    result, history_text, trace_text = _render_three_places(_BadArgumentsLLM(), _EchoTool())

    texts = (result.model_text, history_text, trace_text)
    assert len(set(texts)) == 1
    assert texts[0].startswith("[出错] 工具参数格式错误: ")
    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.INVALID_ARGUMENTS


def test_missing_runtime_renders_same_text_everywhere():
    agent = CodeAgent(
        name="event-check",
        llm=_OneCallLLM(),
        config=_config(),
        max_steps=2,
    )
    recorder = _TraceRecorder()
    agent.trace_logger = recorder

    events = list(agent.stream_run("go"))

    finishes = _of_type(events, StreamEventType.TOOL_CALL_FINISH)
    tool_messages = [m for m in agent.history_manager.get_history() if m.role == "tool"]
    trace = [payload for name, payload, _ in recorder.events if name == "tool_result"]
    result = finishes[0].data["result"]
    assert result.model_text == "❌ 错误：未配置工具注册表"
    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.NO_REGISTRY
    assert tool_messages[-1].content == "❌ 错误：未配置工具注册表"
    assert trace[-1]["result"] == "❌ 错误：未配置工具注册表"


def test_llm_failure_emits_error_then_finishes_with_error_status():
    agent = _agent(_ExplodingLLM())

    events = list(agent.stream_run("go"))

    errors = _of_type(events, StreamEventType.ERROR)
    assert len(errors) == 1
    assert "模型挂了" in errors[0].data["text"]
    assert events[-1].type == StreamEventType.AGENT_FINISH
    assert events[-1].data["result"].status == "error"
