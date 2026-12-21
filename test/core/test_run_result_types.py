"""运行结果纯数据类型：字段、冻结与默认值。"""

from __future__ import annotations

import dataclasses

import pytest

from agents.agent.run import ContextUsage, TokenUsage, ToolOutcome, ToolUsage
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallFailure


def test_token_usage_is_frozen_with_five_fields():
    usage = TokenUsage(
        input_tokens=10,
        output_tokens=2,
        total_tokens=12,
        cached_tokens=3,
        cache_hit_available=True,
    )
    assert usage.input_tokens == 10
    assert usage.output_tokens == 2
    assert usage.total_tokens == 12
    assert usage.cached_tokens == 3
    assert usage.cache_hit_available is True
    with pytest.raises(dataclasses.FrozenInstanceError):
        usage.input_tokens = 1


def test_context_usage_carries_categories_tools_and_summary_calls():
    usage = ContextUsage(
        categories={"system": 1},
        tools={"Noop": ToolUsage(input_tokens=5, calls=2)},
        summary_calls=1,
    )
    assert usage.categories["system"] == 1
    assert usage.tools["Noop"].input_tokens == 5
    assert usage.tools["Noop"].calls == 2
    assert usage.summary_calls == 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        usage.summary_calls = 0


def test_tool_outcome_is_frozen():
    outcome = ToolOutcome(
        tool_name="Noop",
        status=ToolStatus.ERROR,
        failure=ToolCallFailure.TOOL_ERROR,
        count=2,
    )
    assert outcome.tool_name == "Noop"
    assert outcome.status is ToolStatus.ERROR
    assert outcome.failure is ToolCallFailure.TOOL_ERROR
    assert outcome.count == 2
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.count = 0
