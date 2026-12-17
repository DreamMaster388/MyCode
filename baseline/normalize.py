"""模型请求 body 的固定规则归一。"""

from __future__ import annotations

import re
from typing import Any

DATETIME_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\b"
)
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def normalize_requests(
    bodies: list[dict[str, Any]],
    *,
    root: str,
    workspace: str,
) -> list[dict[str, Any]]:
    """按全局固定规则替换易变值，返回规范化后的请求 body 列表。"""
    replacements = sorted(
        ((root, "<ROOT>"), (workspace, "<WORKSPACE>")),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    return [_walk(body, replacements) for body in bodies]


def _walk(value: Any, replacements: list[tuple[str, str]]) -> Any:
    if isinstance(value, str):
        return _normalize_string(value, replacements)
    if isinstance(value, list):
        return [_walk(item, replacements) for item in value]
    if isinstance(value, dict):
        return {key: _walk(item, replacements) for key, item in value.items()}
    return value


def _normalize_string(value: str, replacements: list[tuple[str, str]]) -> str:
    normalized = value
    for source, placeholder in replacements:
        if source:
            normalized = normalized.replace(source, placeholder)
    normalized = DATETIME_RE.sub("<DATETIME>", normalized)
    normalized = UUID_RE.sub("<UUID>", normalized)
    return normalized


__all__ = ["normalize_requests"]

