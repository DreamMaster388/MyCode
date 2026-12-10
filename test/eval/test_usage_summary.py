"""Context usage 汇总与终端格式化的单测。"""
from __future__ import annotations

from eval.usage_summary import (
    empty_context_usage,
    format_context_usage,
    summarize_context_usage,
)


def _usage(categories=None, tools=None, summary_calls=0):
    usage = empty_context_usage()
    usage["categories"].update(categories or {})
    usage["tools"] = tools or {}
    usage["summary_calls"] = summary_calls
    return usage


def test_summarize_context_usage_totals_and_averages():
    results = [
        {"context_usage": _usage({"user": 10, "assistant": 20}, {"Read": {"input_tokens": 5, "calls": 1}}, 2)},
        {"context_usage": _usage({"user": 30, "assistant": 40}, {"Read": {"input_tokens": 10, "calls": 2}}, 1)},
    ]

    summary = summarize_context_usage(results)

    assert summary["count"] == 2
    assert summary["totals"]["categories"]["user"] == 40
    assert summary["totals"]["categories"]["assistant"] == 60
    assert summary["totals"]["tools"]["Read"] == {"input_tokens": 15, "calls": 3}
    assert summary["totals"]["summary_calls"] == 3
    assert summary["averages"]["categories"]["user"] == 20.0
    assert summary["averages"]["tools"]["Read"]["calls"] == 1.5
    assert summary["averages"]["summary_calls"] == 1.5

    lines = format_context_usage(summary)
    assert any("user: 40 / 20.0" in line for line in lines)
    assert any("Read: 3 / 15" in line for line in lines)
    assert any("摘要调用次数: 3 / 1.5" in line for line in lines)


def test_summarize_context_usage_empty_results_is_zero_shape():
    summary = summarize_context_usage([])

    assert summary["count"] == 0
    assert set(summary["totals"]["categories"]) == set(empty_context_usage()["categories"])
    assert all(value == 0 for value in summary["totals"]["categories"].values())
    assert summary["totals"]["tools"] == {}
    assert summary["totals"]["summary_calls"] == 0
    assert summary["averages"]["summary_calls"] == 0.0
