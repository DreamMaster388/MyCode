"""RunState 事件序列单元测试：直接喂事件，断言只累计基础事实。"""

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
from agents.agent.run import RunStatus
from agents.agent.state import RunState
from agents.context.attribution import CATEGORY_KEYS, InputAttribution
from agents.context.summary import SummaryOutcome
from agents.core.llm_response import LLMResponse, ToolCall
from agents.core.message import Message
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallFailure, ToolCallResult


def _llm_event(
    usage,
    *,
    phase="main",
    tool_calls=(),
    attribution=None,
):
    response = LLMResponse(content="", model="m", usage=usage, tool_calls=list(tool_calls))
    return LLMFinished(
        run_index=1,
        step=1,
        timestamp=0.0,
        phase=phase,
        response=response,
        attribution=attribution or InputAttribution(categories={}, tools={}),
    )


def _summary_event(usage):
    outcome = SummaryOutcome(message=Message("摘要", "summary"), mode="normal", usage=usage)
    return SummaryFinished(run_index=1, step=2, timestamp=0.0, outcome=outcome)


def _tool_event(name, status=ToolStatus.SUCCESS, failure=None):
    result = ToolCallResult(status=status, model_text="", failure=failure)
    return ToolCallFinished(
        run_index=1,
        step=1,
        timestamp=0.0,
        tool_call_id="c1",
        tool_name=name,
        result=result,
    )


def _usage(
    input_tokens=10,
    output_tokens=2,
    cached=3,
    available=True,
    *,
    total=None,
    with_cache=True,
):
    payload = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens if total is None else total,
    }
    if with_cache:
        payload["cache_hit_tokens"] = cached
        payload["cache_hit_available"] = available
    return payload


def _snapshot(state):
    return state.snapshot(
        final_text="done",
        status=RunStatus.SUCCESS,
        steps=1,
        duration_seconds=0.5,
    )


def test_empty_usage_marks_cache_unavailable_and_valid_usage_sums():
    state = RunState()
    state(_llm_event({}))
    assert state.total_tokens == 0
    assert _snapshot(state).usage.cache_hit_available is False

    state(_llm_event(_usage(10, 2, 3)))
    assert state.total_tokens == 12
    assert _snapshot(state).usage.cache_hit_available is False

    fresh = RunState()
    fresh(_llm_event(_usage(10, 2, 3)))
    usage = _snapshot(fresh).usage
    assert usage.input_tokens == 10
    assert usage.output_tokens == 2
    assert usage.total_tokens == 12
    assert usage.cached_tokens == 3
    assert usage.cache_hit_available is True


def test_missing_cache_field_marks_unavailable_and_vendor_total_is_used():
    state = RunState()
    state(_llm_event({**_usage(100, 20, 40), "total_tokens": 999}))
    state(_llm_event(_usage(50, 10, 0)))

    usage = _snapshot(state).usage
    assert usage.input_tokens == 150
    assert usage.output_tokens == 30
    assert usage.total_tokens == 1059
    assert usage.cached_tokens == 40
    assert usage.cache_hit_available is True

    no_cache = RunState()
    no_cache(_llm_event(_usage(with_cache=False)))
    assert _snapshot(no_cache).usage.cache_hit_available is False


def test_summary_counts_on_trigger_and_counts_usage_and_input():
    state = RunState()
    state(_summary_event(None))
    assert _snapshot(state).context_usage.summary_calls == 1
    assert _snapshot(state).usage.total_tokens == 0
    assert _snapshot(state).usage.cache_hit_available is False

    state(_summary_event(_usage(30, 5, 0)))
    snapshot = _snapshot(state)
    assert snapshot.context_usage.summary_calls == 2
    assert snapshot.context_usage.categories["summary_call"] == 30
    assert snapshot.usage.total_tokens == 35


def test_summary_input_falls_back_to_input_tokens():
    state = RunState()
    state(_summary_event({"input_tokens": 7, "output_tokens": 1, "total_tokens": 8}))

    snapshot = _snapshot(state)
    assert snapshot.context_usage.categories["summary_call"] == 7
    assert snapshot.usage.total_tokens == 8


def test_attribution_accumulates_categories_and_tool_tokens():
    state = RunState()
    state(
        _llm_event(
            _usage(100, 1),
            attribution=InputAttribution(categories={"system": 40, "user": 60}, tools={"Read": 5}),
        )
    )
    state(
        _llm_event(
            _usage(50, 1),
            attribution=InputAttribution(categories={"user": 50}, tools={"Read": 10, "Bash": 3}),
        )
    )

    snapshot = _snapshot(state)
    assert set(snapshot.context_usage.categories) == set(CATEGORY_KEYS)
    assert snapshot.context_usage.categories["system"] == 40
    assert snapshot.context_usage.categories["user"] == 110
    assert snapshot.context_usage.tools["Read"].input_tokens == 15
    assert snapshot.context_usage.tools["Bash"].input_tokens == 3


def test_main_phase_counts_tool_requests_and_conclude_does_not():
    state = RunState()
    calls = [
        ToolCall(id="c1", name="Read", arguments="{}"),
        ToolCall(id="c2", name="Bash", arguments="{}"),
    ]
    state(_llm_event(_usage(10, 1), phase="main", tool_calls=calls))
    state(_llm_event(_usage(20, 1), phase="conclude", tool_calls=calls))

    tools = _snapshot(state).context_usage.tools
    assert tools["Read"].calls == 1
    assert tools["Bash"].calls == 1
    assert set(tools) == {"Read", "Bash"}


def test_tool_outcomes_group_by_name_status_failure_in_first_seen_order():
    state = RunState()
    state(_tool_event("Bash"))
    state(_tool_event("Missing", ToolStatus.ERROR, ToolCallFailure.UNKNOWN_TOOL))
    state(_tool_event("Bash"))
    state(_tool_event("Echo", ToolStatus.ERROR, ToolCallFailure.INVALID_ARGUMENTS))
    state(_tool_event("Missing", ToolStatus.ERROR, ToolCallFailure.UNKNOWN_TOOL))

    outcomes = _snapshot(state).tool_outcomes
    assert [(o.tool_name, o.status, o.failure, o.count) for o in outcomes] == [
        ("Bash", ToolStatus.SUCCESS, None, 2),
        ("Missing", ToolStatus.ERROR, ToolCallFailure.UNKNOWN_TOOL, 2),
        ("Echo", ToolStatus.ERROR, ToolCallFailure.INVALID_ARGUMENTS, 1),
    ]


def test_tool_name_is_kept_verbatim_and_other_events_are_ignored():
    state = RunState()
    state(_tool_event("  Bash  "))
    state(
        LLMDelta(run_index=1, step=1, timestamp=0.0, kind="content", text="hi"),
    )
    state(
        ToolCallStarted(
            run_index=1, step=1, timestamp=0.0, tool_call_id="c1", tool_name="Bash", args="{}"
        )
    )
    state(ErrorOccurred(run_index=1, step=1, timestamp=0.0, message="boom"))
    state(
        AgentFinished(
            run_index=1,
            step=1,
            timestamp=0.0,
            result=_snapshot(state),
        )
    )

    outcomes = _snapshot(state).tool_outcomes
    assert [o.tool_name for o in outcomes] == ["  Bash  "]
    assert _snapshot(state).usage.input_tokens == 0


def test_snapshot_does_not_share_mutable_state():
    state = RunState()
    state(
        _llm_event(
            _usage(100, 1),
            attribution=InputAttribution(categories={"system": 100}, tools={"Read": 10}),
        )
    )

    first = _snapshot(state)
    first.context_usage.categories["system"] = 0
    first.context_usage.categories["injected"] = 1
    first.context_usage.tools["Read"] = type(first.context_usage.tools["Read"])(
        input_tokens=0, calls=0
    )

    second = _snapshot(state)
    assert second.context_usage.categories["system"] == 100
    assert "injected" not in second.context_usage.categories
    assert second.context_usage.tools["Read"].input_tokens == 10

    state(_llm_event(_usage(50, 1)))
    assert _snapshot(state).usage.input_tokens == 150
    assert second.context_usage.tools["Read"].input_tokens == 10


def test_snapshot_carries_run_metadata_and_independent_usage():
    state = RunState()
    result = state.snapshot(
        final_text="答案",
        status=RunStatus.MAX_STEPS,
        steps=3,
        duration_seconds=1.25,
    )
    assert result.final_text == "答案"
    assert result.status is RunStatus.MAX_STEPS
    assert result.steps == 3
    assert result.duration_seconds == 1.25
    assert result.tool_outcomes == ()
