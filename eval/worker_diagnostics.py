"""worker 诊断统计：从运行结果推导单次运行的工具调用计数。

纯函数，不注册事件监听者；消费 `RunResult.tool_outcomes`，
参数解析失败跳过，其余按工具名累计并判定未知工具与工具错误。
"""

from __future__ import annotations

from typing import Any

from agents.agent.run import RunResult
from agents.tools.response import ToolStatus
from agents.tools.result import ToolCallFailure


def build_diagnostics(result: RunResult) -> dict[str, Any]:
    """从运行结果的工具结果元组产出四项诊断计数。"""
    tool_calls: dict[str, int] = {}
    bash_calls = 0
    unknown_tools = 0
    tool_errors = 0
    for outcome in result.tool_outcomes:
        if outcome.failure is ToolCallFailure.INVALID_ARGUMENTS:
            continue
        name = (outcome.tool_name or "").strip()
        count = outcome.count
        tool_calls[name] = tool_calls.get(name, 0) + count
        if name.lower() == "bash":
            bash_calls += count
        if outcome.failure is ToolCallFailure.UNKNOWN_TOOL:
            unknown_tools += count
        if outcome.status is ToolStatus.ERROR:
            tool_errors += count
    return {
        "tool_calls": tool_calls,
        "bash_calls": bash_calls,
        "unknown_tools": unknown_tools,
        "tool_errors": tool_errors,
    }


__all__ = ["build_diagnostics"]
