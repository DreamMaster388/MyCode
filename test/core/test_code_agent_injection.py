"""CodeAgent 注入装配契约（Seam A）。"""

from helpers import make_context_builder, make_history

from agents.agent.code_agent import CodeAgent
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType
from agents.core.message import Message
from agents.core.streaming import StreamEventType
from agents.tools.registry import ToolRegistry
from agents.tools.runtime import ToolRuntime


class _OneRoundLLM:
    model = "fake-model"

    def __init__(self, text="done"):
        self.text = text
        self.requests = []

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.requests.append(list(messages))
        yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text=self.text)
        yield LLMStreamChunk(
            type=LLMStreamChunkType.DONE,
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        )

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")


class _Recorder:
    def __init__(self):
        self.events = []
        self.finalized = 0

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))

    def finalize(self):
        self.finalized += 1


def _runtime() -> ToolRuntime:
    return ToolRuntime(ToolRegistry())


def test_injected_builder_and_runtime_are_enough_to_construct():
    llm = _OneRoundLLM()
    builder = make_context_builder(llm=llm)

    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=builder,
        tool_runtime=_runtime(),
        max_steps=2,
    )

    result = agent.run("hi")
    assert result.final_text == "done"
    assert [m.role for m in builder.history.get_history()] == ["user", "assistant"]


def test_injected_builder_history_is_the_only_history_used():
    history = make_history()
    history.append(Message("旧消息", "user"))
    llm = _OneRoundLLM()
    builder = make_context_builder(history=history, llm=llm)

    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=builder,
        tool_runtime=_runtime(),
        max_steps=2,
    )
    agent.run("新的")

    roles = [m.role for m in history.get_history()]
    assert roles == ["user", "user", "assistant"]
    sent = llm.requests[0]
    assert [m["content"] for m in sent if m["role"] == "user"] == ["旧消息", "新的"]


def test_injected_trace_recorder_gets_no_session_start_from_agent():
    recorder = _Recorder()
    llm = _OneRoundLLM()
    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=make_context_builder(llm=llm),
        tool_runtime=_runtime(),
        trace_logger=recorder,
        max_steps=2,
    )

    list(agent.stream_run("hi"))

    names = [name for name, _, _ in recorder.events]
    assert "session_start" not in names
    assert "session_end" in names


def test_no_trace_recorder_means_no_trace_calls():
    llm = _OneRoundLLM()
    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=make_context_builder(llm=llm),
        tool_runtime=_runtime(),
        max_steps=2,
    )

    events = list(agent.stream_run("hi"))

    assert events[-1].type == StreamEventType.AGENT_FINISH
    assert agent.trace_logger is None
