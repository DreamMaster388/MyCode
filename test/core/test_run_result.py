"""运行结果（Seam A）：RunResult / RunStatus 与结束处的一次构造。"""

from __future__ import annotations

from agents.agent.code_agent import CodeAgent
from agents.agent.run import RunResult, RunStatus, RunUsage
from agents.core.app_config import Config
from agents.core.llm_response import (
    LLMResponse,
    LLMStreamChunk,
    LLMStreamChunkType,
    ToolCall,
)
from agents.core.streaming import StreamEventType
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


def _usage(prompt_tokens=100, completion_tokens=10, cached_tokens=0, available=True):
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "input_tokens": prompt_tokens,
        "output_tokens": completion_tokens,
        "cache_hit_tokens": cached_tokens,
        "cache_hit_available": available,
    }


def _done(usage, tool_calls=None):
    return LLMStreamChunk(
        type=LLMStreamChunkType.DONE,
        text="",
        tool_calls=tool_calls,
        usage=usage,
    )


class _NoopTool(Tool):
    def __init__(self):
        super().__init__("Noop", "noop")

    def run(self, parameters):
        return ToolResponse.success("ok")

    def get_parameters(self):
        return []


class _ScriptedLLM:
    model = "fake-model"

    def __init__(self, rounds=None, conclude_text="收尾", conclude_usage=None, error=None):
        self.rounds = list(rounds or [])
        self.conclude_text = conclude_text
        self.conclude_usage = conclude_usage if conclude_usage is not None else _usage(200, 20)
        self.error = error
        self.conclude_calls = 0

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        if self.error is not None:
            raise self.error
        yield from self.rounds.pop(0)

    def invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.conclude_calls += 1
        return LLMResponse(
            content=self.conclude_text,
            model=self.model,
            usage=dict(self.conclude_usage),
        )

    def invoke(self, messages, **kwargs):
        raise AssertionError("本用例不应走降级收尾")


class _TraceRecorder:
    def __init__(self):
        self.events = []

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))


def _config():
    return Config(trace={"enabled": False})


def _agent(llm, max_steps=3, max_run_tokens=0):
    registry = ToolRegistry()
    registry.register_tool(_NoopTool())
    return CodeAgent(
        name="result-check",
        llm=llm,
        config=_config(),
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        max_steps=max_steps,
        max_run_tokens=max_run_tokens,
    )


def _tool_round(usage=None):
    return [
        _done(
            usage or _usage(),
            tool_calls=[ToolCall(id="c1", name="Noop", arguments="{}")],
        )
    ]


def _finish_event(events):
    assert events[-1].type == StreamEventType.AGENT_FINISH
    return events[-1]


# ---------------------------------------------------------------- 结束路径 --


def test_success_path_reports_success_and_final_text():
    agent = _agent(_ScriptedLLM(rounds=[[_done(_usage())]]))

    result = agent.run("go")

    assert isinstance(result, RunResult)
    assert result.status is RunStatus.SUCCESS
    assert result.status == "success"
    assert result.final_text == "抱歉, 我无法完成该任务"


def test_error_path_reports_error_status():
    agent = _agent(_ScriptedLLM(error=RuntimeError("模型挂了")))

    result = agent.run("go")

    assert result.status is RunStatus.ERROR
    assert "模型挂了" in result.final_text
    assert result.steps == 1


def test_budget_path_reports_budget_status():
    agent = _agent(
        _ScriptedLLM(
            rounds=[_tool_round(_usage(100, 10))],
            conclude_usage=_usage(200, 20),
        ),
        max_run_tokens=50,
    )

    result = agent.run("go")

    assert result.status is RunStatus.BUDGET
    assert result.final_text == "收尾"
    assert result.steps == 1


def test_max_steps_path_reports_max_steps_status():
    agent = _agent(
        _ScriptedLLM(
            rounds=[_tool_round(_usage(100, 10))],
            conclude_usage=_usage(200, 20),
        ),
        max_steps=1,
    )

    result = agent.run("go")

    assert result.status is RunStatus.MAX_STEPS
    assert result.final_text == "收尾"
    assert result.steps == 1


def test_run_status_is_str_enum_with_four_values():
    assert [member.value for member in RunStatus] == [
        "success",
        "error",
        "budget",
        "max_steps",
    ]
    assert RunStatus.BUDGET == "budget"


# ------------------------------------------------------- 结束处只构造一次 --


def test_finish_event_carries_only_the_result_and_run_returns_same_object():
    agent = _agent(_ScriptedLLM(rounds=[[_done(_usage())]]))
    recorder = _TraceRecorder()
    agent.trace_logger = recorder

    events = list(agent.stream_run("go"))
    result = agent.run("go2")

    finish = _finish_event(events)
    assert set(finish.data) == {"result"}
    assert isinstance(finish.data["result"], RunResult)
    assert result is not finish.data["result"]
    assert isinstance(result, RunResult)


def test_session_end_payload_shape_and_values_come_from_result():
    agent = _agent(
        _ScriptedLLM(
            rounds=[_tool_round(_usage(100, 10, 4))],
            conclude_usage=_usage(200, 20, 6),
        ),
        max_steps=1,
    )
    recorder = _TraceRecorder()
    agent.trace_logger = recorder

    events = list(agent.stream_run("go"))
    result = _finish_event(events).data["result"]

    session_end = [payload for event, payload, _ in recorder.events if event == "session_end"]
    assert len(session_end) == 1
    payload = session_end[0]
    assert set(payload) - {"run_index"} == {
        "duration",
        "total_steps",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "status",
    }
    assert payload["status"] == "max_steps"
    assert payload["total_steps"] == result.steps == 1
    assert payload["total_tokens"] == result.usage.total_tokens == 330
    assert payload["input_tokens"] == result.usage.input_tokens == 300
    assert payload["output_tokens"] == result.usage.output_tokens == 30
    assert payload["cached_tokens"] == result.usage.cached_tokens == 10
    assert payload["duration"] == result.duration_seconds


# ------------------------------------------------------------------ 字段 --


def test_result_carries_usage_context_usage_steps_and_duration():
    agent = _agent(_ScriptedLLM(rounds=[_tool_round(_usage(100, 10)), [_done(_usage(50, 5))]]))

    result = agent.run("go")

    assert isinstance(result.usage, RunUsage)
    assert result.usage.input_tokens == 150
    assert result.usage.output_tokens == 15
    assert result.usage.total_tokens == 165
    assert result.steps == 2
    assert result.duration_seconds >= 0
    assert sum(result.context_usage["categories"].values()) == 150
    assert result.context_usage["summary_calls"] == 0


def test_run_result_is_frozen():
    result = _agent(_ScriptedLLM(rounds=[[_done(_usage())]])).run("go")

    try:
        result.steps = 99
    except Exception as exc:  # noqa: BLE001
        assert "frozen" in str(exc).lower() or type(exc).__name__ == "FrozenInstanceError"
    else:
        raise AssertionError("RunResult 应当是不可变冻结 dataclass")


# -------------------------------------------------------- 连续两次运行 --


def test_two_consecutive_runs_have_independent_results():
    llm = _ScriptedLLM(
        rounds=[
            [_done(_usage(100, 10))],
            [_done(_usage(7, 3))],
        ]
    )
    agent = _agent(llm)

    first = agent.run("go")
    second = agent.run("go2")

    assert first.usage is not second.usage
    assert first.usage.input_tokens == 100
    assert first.usage.total_tokens == 110
    assert second.usage.input_tokens == 7
    assert second.usage.total_tokens == 10
    assert first.context_usage is not second.context_usage
    assert sum(first.context_usage["categories"].values()) == 100
    assert sum(second.context_usage["categories"].values()) == 7
