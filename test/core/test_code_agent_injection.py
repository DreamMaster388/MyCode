"""CodeAgent 注入装配契约（Seam A）。"""

from helpers import StreamLLM, make_context_builder, make_history, stream_chunks

from agents.agent.code_agent import CodeAgent
from agents.core.message import Message
from agents.observability.trace_recorder import TraceRecorder
from agents.tools.registry import ToolRegistry
from agents.tools.runtime import ToolRuntime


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
    llm = StreamLLM(
        [
            stream_chunks(
                text="done", usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
            )
        ]
    )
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
    llm = StreamLLM(
        [
            stream_chunks(
                text="done", usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
            )
        ]
    )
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
    llm = StreamLLM(
        [
            stream_chunks(
                text="done", usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
            )
        ]
    )
    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=make_context_builder(llm=llm),
        tool_runtime=_runtime(),
        listeners=[TraceRecorder(recorder)],
        max_steps=2,
    )

    agent.run("hi")

    names = [name for name, _, _ in recorder.events]
    assert "session_start" not in names
    assert names == ["model_output", "session_end"]
    assert recorder.finalized == 0


def test_no_listeners_means_no_consumer_is_called():
    llm = StreamLLM(
        [
            stream_chunks(
                text="done", usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6}
            )
        ]
    )
    agent = CodeAgent(
        name="injected",
        llm=llm,
        context_builder=make_context_builder(llm=llm),
        tool_runtime=_runtime(),
        max_steps=2,
    )

    result = agent.run("hi")

    assert result.final_text == "done"
    assert agent.listeners == []
