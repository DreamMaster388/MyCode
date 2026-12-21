"""单次输入归因函数：类别分配、工具分配、无状态与非法输入回退。"""

from __future__ import annotations

from agents.context.attribution import CATEGORY_KEYS, InputAttribution, attribute_input
from agents.context.builder import ContextBuildResult


def _context(messages, labels, *, summary=None):
    return ContextBuildResult(
        messages=messages,
        labels=labels,
        summary=summary,
        history_revision=0,
        history_max_id=0,
    )


def test_zero_or_missing_prompt_tokens_yields_zero_attribution():
    context = _context([{"role": "user", "content": "hi"}], ["user"])

    for value in (None, 0, -5):
        attribution = attribute_input(context, None, value)
        assert set(attribution.categories) == set(CATEGORY_KEYS)
        assert sum(attribution.categories.values()) == 0
        assert attribution.tools == {}


def test_categories_sum_to_prompt_tokens():
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "fix it"},
        {"role": "assistant", "content": "ok"},
    ]
    context = _context(messages, ["system", "user", "assistant"])

    attribution = attribute_input(context, None, 100)

    assert sum(attribution.categories.values()) == 100
    assert attribution.categories["assistant"] > 0
    assert attribution.tools == {}


def test_tool_arguments_split_follows_arguments_length():
    messages = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "Bash", "arguments": "{}"}},
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "Read", "arguments": "x" * 212},
                },
            ],
        }
    ]
    context = _context(messages, ["assistant"])

    attribution = attribute_input(context, None, 10000)

    bash = attribution.tools["Bash"]
    read = attribution.tools["Read"]
    assert bash > 0
    assert read > 50 * bash
    assert bash + read <= attribution.categories["assistant"]


def test_tool_result_tokens_map_to_originating_tool():
    base = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "Noop", "arguments": "{}"}}
            ],
        }
    ]

    def tokens(with_result: bool) -> int:
        messages = list(base)
        labels = ["assistant"]
        if with_result:
            messages.append({"role": "tool", "tool_call_id": "c1", "content": "x" * 500})
            labels.append("tool_result")
        out = attribute_input(_context(messages, labels), None, 10000)
        assert "unknown" not in out.tools
        return out.tools["Noop"]

    assert tokens(True) > tokens(False) + 100


def test_tool_schema_share_counts_as_category():
    context = _context([{"role": "user", "content": "hi"}], ["user"])
    schemas = [{"type": "function", "function": {"name": "Noop", "parameters": {}}}]

    with_schemas = attribute_input(context, schemas, 100)
    without = attribute_input(context, None, 100)

    assert with_schemas.categories["tool_schema"] > 0
    assert without.categories["tool_schema"] == 0


def test_attribute_input_is_stateless_and_returns_independent_maps():
    context = _context([{"role": "user", "content": "hi"}], ["user"])

    first = attribute_input(context, None, 100)
    second = attribute_input(context, None, 100)

    assert first == second
    assert first is not second
    assert first.categories is not second.categories
    first.categories["user"] = 0
    assert second.categories["user"] == 100
    assert isinstance(first, InputAttribution)


def test_unknown_tool_call_name_normalized_to_unknown():
    messages = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"arguments": "{}"}}],
        }
    ]
    context = _context(messages, ["assistant"])

    attribution = attribute_input(context, None, 10000)

    assert "unknown" in attribution.tools
