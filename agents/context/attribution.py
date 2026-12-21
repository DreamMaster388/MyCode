"""单次请求的输入 token 归因：无状态函数，不跨请求累计。

只处理输入 token；类别合计在拿到真实 prompt_tokens 后按长度份额精确分配。
工具区是同一批输入 token 的第二视角：从类别分配值里切出参数与结果份额，
按工具名汇总，不与类别区相加。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .builder import ContextBuildResult

CATEGORY_KEYS = (
    "system",
    "tool_schema",
    "user",
    "assistant",
    "tool_result",
    "summary_message",
    "summary_call",
    "conclude_instruction",
)


@dataclass(frozen=True)
class InputAttribution:
    """一次请求的输入 token 归因结果：类别 map 与工具 map。"""

    categories: dict[str, int]
    tools: dict[str, int]


def _payload_length(value: Any) -> int:
    """按实际发送 payload 的 JSON 字符串长度计量，避免把内部字段算进去。"""
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def _category_from_message(message: dict[str, Any]) -> str:
    role = message.get("role")
    if role == "system":
        return "system"
    if role == "assistant":
        return "assistant"
    if role == "tool":
        return "tool_result"
    if role == "summary":
        return "summary_message"
    return "user"


def _allocate(total: int, lengths: Sequence[int]) -> list[int]:
    """最大余数法：整数分配之和严格等于 total。"""
    if total <= 0 or not lengths:
        return [0] * len(lengths)
    denominator = sum(lengths)
    if denominator <= 0:
        return [0] * len(lengths)

    raw = [total * length / denominator for length in lengths]
    allocated = [int(value) for value in raw]
    remaining = total - sum(allocated)
    order = sorted(
        range(len(lengths)),
        key=lambda index: (raw[index] - allocated[index], lengths[index]),
        reverse=True,
    )
    for index in order[:remaining]:
        allocated[index] += 1
    return allocated


def _arguments_length(function: dict[str, Any]) -> int:
    """工具参数的发送长度：字符串按字符数，其余按序列化 JSON 计。"""
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        return len(arguments)
    return _payload_length(arguments) if arguments is not None else 0


@dataclass
class _ToolCall:
    tool_name: str
    arguments_length: int


@dataclass
class _Segment:
    category: str
    length: int
    tool_calls: list[_ToolCall]
    tool_result_name: str | None


def _call_names(messages: list[dict[str, Any]]) -> dict[str, str]:
    """从本次请求的助手消息现算 tool_call_id -> 工具名映射。"""
    names: dict[str, str] = {}
    for message in messages:
        for tool_call in message.get("tool_calls") or []:
            call_id = tool_call.get("id")
            function = tool_call.get("function") or {}
            name = function.get("name") or "unknown"
            if call_id:
                names[call_id] = name
    return names


def _segments(
    messages: list[dict[str, Any]],
    labels: list[str],
    schemas: list[dict[str, Any]] | None,
) -> list[_Segment]:
    segments: list[_Segment] = []
    if schemas:
        segments.append(_Segment("tool_schema", _payload_length(schemas), [], None))
    names = _call_names(messages)
    for index, message in enumerate(messages):
        label = labels[index] if index < len(labels) else None
        category = label if label in CATEGORY_KEYS else _category_from_message(message)
        tool_calls: list[_ToolCall] = []
        tool_result_name: str | None = None
        if category == "assistant":
            for tool_call in message.get("tool_calls") or []:
                function = tool_call.get("function") or {}
                tool_calls.append(
                    _ToolCall(
                        tool_name=function.get("name") or "unknown",
                        arguments_length=_arguments_length(function),
                    )
                )
        elif category == "tool_result":
            call_id = message.get("tool_call_id")
            tool_result_name = names.get(call_id) or "unknown"
        segments.append(_Segment(category, _payload_length(message), tool_calls, tool_result_name))
    return segments


def attribute_input(
    context: ContextBuildResult,
    schemas: list[dict[str, Any]] | None,
    prompt_tokens: int | None,
) -> InputAttribution:
    """把一次请求的真实输入 token 按长度份额归因到类别与工具。"""
    categories: dict[str, int] = {key: 0 for key in CATEGORY_KEYS}
    tools: dict[str, int] = {}

    def add_tool(tool_name: str, tokens: int) -> None:
        if tokens <= 0:
            return
        key = tool_name or "unknown"
        tools[key] = tools.get(key, 0) + tokens

    if not isinstance(prompt_tokens, int) or prompt_tokens <= 0:
        return InputAttribution(categories=categories, tools=tools)

    segments = _segments(context.messages, context.labels, schemas)
    allocations = _allocate(prompt_tokens, [segment.length for segment in segments])
    for segment, tokens in zip(segments, allocations):
        categories[segment.category] += tokens
        if segment.category == "assistant":
            lengths = [call.arguments_length for call in segment.tool_calls]
            total_length = sum(lengths)
            if tokens > 0 and total_length > 0 and segment.length > 0:
                parameter_tokens = int(tokens * total_length / segment.length)
                for call, share in zip(segment.tool_calls, _allocate(parameter_tokens, lengths)):
                    add_tool(call.tool_name, share)
        elif segment.category == "tool_result" and segment.tool_result_name:
            add_tool(segment.tool_result_name, tokens)
    return InputAttribution(categories=categories, tools=tools)


__all__ = ["CATEGORY_KEYS", "InputAttribution", "attribute_input"]
