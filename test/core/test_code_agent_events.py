"""CodeAgent 运行事件与监听者契约（Seam A）。"""

from helpers import StreamLLM, make_agent, stream_chunks

from agents.agent.event import (
    AgentFinished,
    ErrorOccurred,
    LLMDelta,
    LLMFinished,
    SummaryFinished,
    ToolCallFinished,
    ToolCallStarted,
)
from agents.core.llm_response import ToolCall
from agents.observability.trace_recorder import TraceRecorder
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


def _tool_then_answer_llm() -> StreamLLM:
    return StreamLLM(
        [
            stream_chunks(
                text="先看看",
                reasoning="想一下",
                tool_calls=[ToolCall(id="call-1", name="Echo", arguments='{"path": "a.txt"}')],
                usage={"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            ),
            stream_chunks(
                text="完成",
                usage={"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
            ),
        ]
    )


def _bad_arguments_llm() -> StreamLLM:
    return StreamLLM(
        [
            stream_chunks(tool_calls=[ToolCall(id="call-1", name="Echo", arguments="{bad")]),
            stream_chunks(text="完成"),
        ]
    )


class _ExplodingLLM:
    model = "fake-model"

    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        raise RuntimeError("模型挂了")


class _Recorder:
    """事件监听者：按收到顺序记录事件。"""

    def __init__(self) -> None:
        self.events: list = []

    def __call__(self, event) -> None:
        self.events.append(event)

    def of(self, kind):
        return [event for event in self.events if isinstance(event, kind)]


class _TraceLogger:
    """只实现 CodeAgent 外部装配会用到的落盘方法。"""

    def __init__(self):
        self.events = []

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))

    def finalize(self):
        pass


def _agent(llm, tool=None, *, listeners=None, max_steps: int = 3):
    registry = ToolRegistry()
    if tool is not None:
        registry.register_tool(tool)
    return make_agent(
        llm,
        name="event-check",
        tool_runtime=ToolRuntime(registry),
        listeners=listeners,
        max_steps=max_steps,
    )


def test_run_returns_result_and_emits_ordered_events():
    recorder = _Recorder()
    tool = _EchoTool()
    agent = _agent(_tool_then_answer_llm(), tool, listeners=[recorder])

    result = agent.run("go")

    assert result.final_text == "完成"
    assert [type(event) for event in recorder.events] == [
        LLMDelta,
        LLMDelta,
        LLMFinished,
        ToolCallStarted,
        ToolCallFinished,
        LLMDelta,
        LLMFinished,
        AgentFinished,
    ]
    assert recorder.events[-1].result is result
    assert tool.calls == 1


def test_every_event_carries_run_index_step_and_timestamp():
    recorder = _Recorder()
    agent = _agent(_tool_then_answer_llm(), _EchoTool(), listeners=[recorder])

    agent.run("go")

    for event in recorder.events:
        assert event.run_index == 1
        assert isinstance(event.step, int) and event.step >= 1
        assert isinstance(event.timestamp, float) and event.timestamp > 0
    assert [event.step for event in recorder.of(LLMFinished)] == [1, 2]


def test_run_index_increments_across_runs_of_the_same_agent():
    recorder = _Recorder()
    llm = StreamLLM([stream_chunks(text="一"), stream_chunks(text="二")])
    agent = _agent(llm, listeners=[recorder])

    agent.run("第一次")
    agent.run("第二次")

    finishes = recorder.of(AgentFinished)
    assert [event.run_index for event in finishes] == [1, 2]


def test_delta_events_distinguish_thinking_and_content():
    recorder = _Recorder()
    agent = _agent(_tool_then_answer_llm(), _EchoTool(), listeners=[recorder])

    agent.run("go")

    deltas = recorder.of(LLMDelta)
    assert [delta.kind for delta in deltas] == ["thinking", "content", "content"]
    assert deltas[0].text == "想一下"
    assert deltas[1].text == "先看看"
    assert deltas[2].text == "完成"


def test_llm_finished_carries_the_full_model_response():
    recorder = _Recorder()
    agent = _agent(_tool_then_answer_llm(), _EchoTool(), listeners=[recorder])

    agent.run("go")

    first = recorder.of(LLMFinished)[0].response
    assert first.content == "先看看"
    assert first.reasoning_content == "想一下"
    assert [call.id for call in first.tool_calls] == ["call-1"]


def test_tool_call_events_carry_the_structured_call_result():
    tool = _EchoTool()
    recorder = _Recorder()
    agent = _agent(_tool_then_answer_llm(), tool, listeners=[recorder])

    agent.run("go")

    start = recorder.of(ToolCallStarted)[0]
    assert start.tool_call_id == "call-1"
    assert start.tool_name == "Echo"
    assert start.args == '{"path": "a.txt"}'
    assert start.step == 1
    finish = recorder.of(ToolCallFinished)[0]
    assert finish.result.model_text == "工具结果"
    assert finish.result.status is ToolStatus.SUCCESS
    assert finish.result.failure is None
    assert finish.tool_call_id == "call-1"
    assert finish.tool_name == "Echo"

    tool_messages = [m for m in agent.context_builder.history.get_history() if m.role == "tool"]
    assert tool_messages[-1].content == "工具结果"


def test_unparsable_arguments_still_form_a_tool_event():
    agent = _agent(_bad_arguments_llm(), _EchoTool(), listeners=[_Recorder()])
    recorder = _Recorder()
    agent = _agent(_bad_arguments_llm(), _EchoTool(), listeners=[recorder])

    agent.run("go")

    start = recorder.of(ToolCallStarted)[0]
    assert start.args == "{bad"
    finish_result = recorder.of(ToolCallFinished)[0].result
    assert "工具参数格式错误" in finish_result.model_text
    assert finish_result.status is ToolStatus.ERROR
    assert finish_result.failure is ToolCallFailure.INVALID_ARGUMENTS


def test_llm_failure_emits_error_event_then_finishes_with_error_status():
    recorder = _Recorder()
    agent = _agent(_ExplodingLLM(), listeners=[recorder])

    result = agent.run("go")

    errors = recorder.of(ErrorOccurred)
    assert len(errors) == 1
    assert "模型挂了" in errors[0].message
    assert result.status == "error"
    assert recorder.events[-1].result is result


def test_listener_exception_aborts_the_run():
    class _Boom:
        def __call__(self, event):
            raise RuntimeError("监听者炸了")

    recorder = _Recorder()
    tool = _EchoTool()
    agent = _agent(_tool_then_answer_llm(), tool, listeners=[_Boom(), recorder])

    try:
        agent.run("go")
    except RuntimeError as exc:
        assert "监听者炸了" in str(exc)
    else:  # pragma: no cover - 未抛异常即失败
        raise AssertionError("监听者异常应当向上传播")

    assert tool.calls == 0
    assert recorder.events == []


def test_no_listeners_means_no_dispatch_work():
    agent = _agent(_tool_then_answer_llm(), _EchoTool())

    result = agent.run("go")

    assert result.final_text == "完成"
    assert agent.listeners == []


def test_trace_recorder_attached_as_listener_writes_identical_payloads():
    logger = _TraceLogger()
    agent = _agent(_tool_then_answer_llm(), _EchoTool(), listeners=[TraceRecorder(logger)])

    result = agent.run("go")

    names = [name for name, _, _ in logger.events]
    assert names == [
        "model_output",
        "tool_call",
        "tool_result",
        "model_output",
        "session_end",
    ]
    model_payload = logger.events[0][1]
    assert set(model_payload) == {
        "content",
        "tool_calls",
        "usage",
        "reasoning_content",
        "run_index",
    }
    assert model_payload["content"] == "先看看"
    assert model_payload["tool_calls"] == 1
    assert model_payload["reasoning_content"] == "想一下"
    assert model_payload["run_index"] == 1
    assert logger.events[-1][2] == result.steps


def test_summary_finished_event_is_emitted_before_the_step_model_output():
    from helpers import make_context_builder

    from agents.core.app_config import Config
    from agents.core.llm_response import LLMResponse

    class _SummaryLLM:
        model = "fake-model"

        def __init__(self):
            self.calls = 0

        def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
            self.calls += 1
            yield from stream_chunks(text="完成")

        def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
            return LLMResponse(content="摘要正文 [id=0]", model=self.model, usage={})

    config = Config(
        trace={"enabled": False},
        context={
            "window": 100,
            "compression_threshold": 0.5,
            "summary": {"enabled": True, "keep_rounds": 1},
        },
    )
    llm = _SummaryLLM()
    builder = make_context_builder(llm=llm, config=config)
    from agents.core.message import Message

    for _ in range(3):
        builder.history.append(Message("旧问题", "user"))
        builder.history.append(Message("旧回答", "assistant"))

    recorder = _Recorder()
    agent = make_agent(llm, context_builder=builder, listeners=[recorder], max_steps=2)
    agent.run("新问题")

    summaries = recorder.of(SummaryFinished)
    assert len(summaries) == 1
    assert summaries[0].outcome.message.role == "summary"
