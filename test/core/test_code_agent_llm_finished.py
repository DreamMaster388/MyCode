"""模型完成事件携带阶段与输入归因。"""

from __future__ import annotations

from helpers import StreamLLM, make_agent, stream_chunks

from agents.agent.event import LLMFinished
from agents.context.attribution import InputAttribution
from agents.core.llm_response import LLMResponse, ToolCall
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


class _Recorder:
    def __init__(self):
        self.events = []

    def __call__(self, event):
        self.events.append(event)

    def of(self, kind):
        return [event for event in self.events if isinstance(event, kind)]


class _EchoTool(Tool):
    def __init__(self):
        super().__init__("Echo", "echo")

    def run(self, parameters):
        return ToolResponse.success("ok")

    def get_parameters(self):
        return []


def _usage(prompt_tokens, completion_tokens=1):
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "input_tokens": prompt_tokens,
        "output_tokens": completion_tokens,
        "cache_hit_tokens": 0,
        "cache_hit_available": True,
    }


class _ConcludeLLM:
    model = "fake-model"

    def __init__(self, conclude_usage=None, conclude_text="done", fail_conclude=False):
        self.conclude_usage = conclude_usage
        self.conclude_text = conclude_text
        self.fail_conclude = fail_conclude

    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        yield from stream_chunks(
            tool_calls=[ToolCall(id="c1", name="Echo", arguments="{}")],
            usage=_usage(100),
        )

    def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
        if self.fail_conclude:
            raise RuntimeError("boom")
        usage = self.conclude_usage if self.conclude_usage is not None else _usage(40)
        return LLMResponse(content=self.conclude_text, model="fake-model", usage=usage)


def _agent(llm, *, max_steps=1, with_tool=True):
    registry = ToolRegistry()
    if with_tool:
        registry.register_tool(_EchoTool())
    return make_agent(
        llm,
        name="phase",
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        max_steps=max_steps,
    )


def test_main_loop_finished_event_has_phase_and_attribution():
    recorder = _Recorder()
    llm = StreamLLM(
        [
            stream_chunks(
                text="answer",
                usage=_usage(100),
            )
        ]
    )
    agent = _agent(llm, max_steps=3)
    agent.listeners.append(recorder)

    agent.run("fix it")

    finished = recorder.of(LLMFinished)
    assert len(finished) == 1
    assert finished[0].phase == "main"
    assert isinstance(finished[0].attribution, InputAttribution)
    assert sum(finished[0].attribution.categories.values()) == 100
    assert "tool_schema" in finished[0].attribution.categories
    assert finished[0].attribution.categories["tool_schema"] > 0


def test_conclude_finished_event_has_conclude_phase():
    recorder = _Recorder()
    llm = _ConcludeLLM()
    agent = _agent(llm, max_steps=1)
    agent.listeners.append(recorder)

    agent.run("fix it")

    finished = recorder.of(LLMFinished)
    phases = [event.phase for event in finished]
    assert phases == ["main", "conclude"]
    conclude = finished[1]
    assert sum(conclude.attribution.categories.values()) == 40
    assert conclude.attribution.categories["conclude_instruction"] > 0
    assert conclude.attribution.categories["tool_schema"] > 0


def test_conclude_degraded_path_has_empty_tool_schema():
    recorder = _Recorder()
    llm = _ConcludeLLM()
    agent = _agent(llm, max_steps=2)
    agent.listeners.append(recorder)
    # 降级路径：主通道抛异常，回落到无工具 invoke
    agent.llm = _FallbackConcludeLLM()
    agent.run("fix it")

    finished = recorder.of(LLMFinished)
    conclude = finished[-1]
    assert conclude.phase == "conclude"
    assert conclude.attribution.categories["tool_schema"] == 0
    assert conclude.attribution.categories["conclude_instruction"] > 0


class _FallbackConcludeLLM(_ConcludeLLM):
    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        yield from stream_chunks(
            tool_calls=[ToolCall(id="c1", name="Echo", arguments="{}")],
            usage=_usage(100),
        )

    def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
        if tools:
            raise RuntimeError("tools unsupported")
        return LLMResponse(content="fallback", model="fake-model", usage=_usage(40))


def test_failed_conclude_emits_no_conclude_finished_event():
    recorder = _Recorder()
    llm = _ConcludeLLM(fail_conclude=True)
    agent = _agent(llm, max_steps=1)
    agent.listeners.append(recorder)

    agent.run("fix it")

    finished = recorder.of(LLMFinished)
    assert [event.phase for event in finished] == ["main"]
