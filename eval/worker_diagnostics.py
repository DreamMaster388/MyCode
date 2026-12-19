"""worker 诊断统计：从公开运行事件累计单次运行的工具调用计数。

按单次运行新建一份，逐事件消费，不持有 Agent 引用。
"""

from __future__ import annotations

from typing import Any

from agents.core.streaming import StreamEvent, StreamEventType
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallFailure, ToolCallResult


class WorkerDiagnostics:
    """单次运行的诊断计数。

    只消费工具调用完成事件：参数解析失败整条跳过，其余按工具名累计，
    并从结构化调用结果的状态与失败原因判定未知工具与工具错误。
    """

    def __init__(self) -> None:
        self._tool_calls: dict[str, int] = {}
        self._bash_calls = 0
        self._unknown_tools = 0
        self._tool_errors = 0

    def record(self, event: StreamEvent) -> None:
        """消费一个公开运行事件。"""
        if event.type is not StreamEventType.TOOL_CALL_FINISH:
            return
        result: ToolCallResult = event.data["result"]
        if result.failure is ToolCallFailure.INVALID_ARGUMENTS:
            return
        key = (event.data.get("tool_name") or "").strip()
        self._tool_calls[key] = self._tool_calls.get(key, 0) + 1
        if key.lower() == "bash":
            self._bash_calls += 1
        if result.failure is ToolCallFailure.UNKNOWN_TOOL:
            self._unknown_tools += 1
        if result.status is ToolStatus.ERROR:
            self._tool_errors += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_calls": dict(self._tool_calls),
            "bash_calls": self._bash_calls,
            "unknown_tools": self._unknown_tools,
            "tool_errors": self._tool_errors,
        }


__all__ = ["WorkerDiagnostics"]
