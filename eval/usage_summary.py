"""单实例结果的上下文用量零值形状。"""

from __future__ import annotations

from typing import Any

from agents.context.attribution import CATEGORY_KEYS


def empty_context_usage() -> dict[str, Any]:
    """固定形状的零值，供早退/无用量实例使用。"""
    return {
        "categories": {key: 0 for key in CATEGORY_KEYS},
        "tools": {},
        "summary_calls": 0,
    }


def serialize_context_usage(usage) -> dict[str, Any]:
    """把 ContextUsage 转回 worker 上报的固定 JSON 形状。"""
    return {
        "categories": dict(usage.categories),
        "tools": {
            name: {"input_tokens": entry.input_tokens, "calls": entry.calls}
            for name, entry in usage.tools.items()
        },
        "summary_calls": usage.summary_calls,
    }


__all__ = ["empty_context_usage", "serialize_context_usage"]
