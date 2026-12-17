"""单实例结果的上下文用量零值形状。"""

from __future__ import annotations

from typing import Any, Dict

from agents.context.usage import CATEGORY_KEYS


def empty_context_usage() -> Dict[str, Any]:
    """固定形状的零值，供早退/无用量实例使用。"""
    return {
        "categories": {key: 0 for key in CATEGORY_KEYS},
        "tools": {},
        "summary_calls": 0,
    }


__all__ = ["empty_context_usage"]
