"""Trace 映射适配器（Seam B）：运行事件 → 既有 trace 事件名与 payload。"""

from __future__ import annotations

from agents.agent.event import (
    AgentFinished,
    ErrorOccurred,
    LLMDelta,
    LLMFinished,
    SummaryFinished,
    ToolCallFinished,
    ToolCallStarted,
)
from agents.agent.run import ContextUsage, RunResult, RunStatus, TokenUsage
from agents.context.attribution import InputAttribution
from agents.context.summary import SummaryOutcome
from agents.core.llm_response import LLMResponse, ToolCall
from agents.core.message import Message
from agents.observability.trace_recorder import TraceRecorder
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallResult


class _Logger:
    def __init__(self):
        self.events = []
        self.finalized = 0

    def log_event(self, event, payload, step=None):
        self.events.append((event, payload, step))

    def finalize(self):
        self.finalized += 1


def _run_result(**overrides):
    values = {
        "final_text": "完成",
        "status": RunStatus.MAX_STEPS,
        "steps": 3,
        "duration_seconds": 1.5,
        "usage": TokenUsage(
            input_tokens=100,
            output_tokens=30,
            total_tokens=130,
            cached_tokens=4,
            cache_hit_available=True,
        ),
        "context_usage": ContextUsage(categories={}, tools={}, summary_calls=0),
    }
    values.update(overrides)
    return RunResult(**values)


def _recorder():
    logger = _Logger()
    return logger, TraceRecorder(logger)


def test_llm_finished_maps_to_model_output_with_full_payload():
    logger, record = _recorder()
    response = LLMResponse(
        content="正文",
        model="m",
        tool_calls=[
            ToolCall(id="c1", name="Echo", arguments="{}"),
            ToolCall(id="c2", name="B", arguments="{}"),
        ],
        usage={"prompt_tokens": 7},
        reasoning_content="想一下",
    )

    record(
        LLMFinished(
            run_index=2,
            step=4,
            timestamp=1.0,
            phase="main",
            response=response,
            attribution=InputAttribution(categories={}, tools={}),
        )
    )

    assert len(logger.events) == 1
    name, payload, step = logger.events[0]
    assert name == "model_output"
    assert step == 4
    assert set(payload) == {"content", "tool_calls", "usage", "reasoning_content", "run_index"}
    assert payload["content"] == "正文"
    assert payload["tool_calls"] == 2
    assert payload["usage"] == {"prompt_tokens": 7}
    assert payload["reasoning_content"] == "想一下"
    assert payload["run_index"] == 2


def test_conclude_model_output_carries_reasoning_content_key_as_none():
    logger, record = _recorder()
    response = LLMResponse(content="收尾", model="m", usage={"prompt_tokens": 3})

    record(
        LLMFinished(
            run_index=1,
            step=5,
            timestamp=1.0,
            phase="conclude",
            response=response,
            attribution=InputAttribution(categories={}, tools={}),
        )
    )

    payload = logger.events[0][1]
    assert payload["tool_calls"] == 0
    assert payload["reasoning_content"] is None
    assert payload["usage"] == {"prompt_tokens": 3}


def test_llm_finished_normalizes_missing_usage_to_empty_dict():
    logger, record = _recorder()
    response = LLMResponse(content="", model="m", usage={})

    record(
        LLMFinished(
            run_index=1,
            step=1,
            timestamp=1.0,
            phase="main",
            response=response,
            attribution=InputAttribution(categories={}, tools={}),
        )
    )

    payload = logger.events[0][1]
    assert payload["usage"] == {}
    assert payload["content"] == ""


def test_summary_finished_maps_to_summary():
    logger, record = _recorder()
    outcome = SummaryOutcome(
        message=Message("【历史对话摘要】", "summary"),
        mode="incremental",
        usage={"prompt_tokens": 5},
        degraded=False,
        error=None,
        latency_ms=12,
    )

    record(SummaryFinished(run_index=1, step=3, timestamp=1.0, outcome=outcome))

    name, payload, step = logger.events[0]
    assert name == "summary"
    assert step == 3
    assert set(payload) == {
        "mode",
        "degraded",
        "error",
        "usage",
        "latency_ms",
        "content",
        "run_index",
    }
    assert payload["mode"] == "incremental"
    assert payload["degraded"] is False
    assert payload["usage"] == {"prompt_tokens": 5}
    assert payload["latency_ms"] == 12
    assert payload["content"] == "【历史对话摘要】"
    assert payload["run_index"] == 1


def test_tool_call_started_and_finished_map_to_tool_call_and_tool_result():
    logger, record = _recorder()

    record(
        ToolCallStarted(
            run_index=1, step=2, timestamp=1.0, tool_call_id="c1", tool_name="Echo", args="{bad"
        )
    )
    record(
        ToolCallFinished(
            run_index=1,
            step=2,
            timestamp=2.0,
            tool_call_id="c1",
            tool_name="Echo",
            result=ToolCallResult(ToolStatus.ERROR, "❌ 错误 [X]: 不行"),
        )
    )

    assert [event[0] for event in logger.events] == ["tool_call", "tool_result"]
    start_payload = logger.events[0][1]
    assert set(start_payload) == {"tool_name", "tool_call_id", "args", "run_index"}
    assert start_payload == {
        "tool_name": "Echo",
        "tool_call_id": "c1",
        "args": "{bad",
        "run_index": 1,
    }
    finish_payload = logger.events[1][1]
    assert set(finish_payload) == {"tool_name", "tool_call_id", "result", "run_index"}
    assert finish_payload["result"] == "❌ 错误 [X]: 不行"
    assert "args" not in finish_payload


def test_agent_finished_maps_to_session_end_from_result_fields():
    logger, record = _recorder()
    result = _run_result()

    record(AgentFinished(run_index=3, step=result.steps, timestamp=1.0, result=result))

    name, payload, step = logger.events[0]
    assert name == "session_end"
    assert step == result.steps
    assert set(payload) == {
        "duration",
        "total_steps",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "cached_tokens",
        "status",
        "run_index",
    }
    assert payload["duration"] == 1.5
    assert payload["total_steps"] == 3
    assert payload["total_tokens"] == 130
    assert payload["input_tokens"] == 100
    assert payload["output_tokens"] == 30
    assert payload["cached_tokens"] == 4
    assert payload["status"] == "max_steps"
    assert payload["run_index"] == 3


def test_delta_and_error_events_write_no_trace():
    logger, record = _recorder()

    record(LLMDelta(run_index=1, step=1, timestamp=1.0, kind="thinking", text="想"))
    record(LLMDelta(run_index=1, step=1, timestamp=1.1, kind="content", text="说"))
    record(ErrorOccurred(run_index=1, step=1, timestamp=1.2, message="[出错] LLM 调用失败"))

    assert logger.events == []


def test_recorder_never_finalizes_the_logger():
    logger, record = _recorder()
    record(AgentFinished(run_index=1, step=1, timestamp=1.0, result=_run_result()))

    assert logger.finalized == 0
