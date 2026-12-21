"""运行结果纯数据类型：用量、上下文用量、工具结果与结束原因。

只承载数据，不提供累加方法；运行期的累计由 `RunState` 负责，运行结束由它快照出 `RunResult`。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..tools.response import ToolStatus
from ..tools.result import ToolCallFailure


class RunStatus(str, Enum):
    """一次运行的结束原因；值即既有 session_end 使用的字符串。"""

    SUCCESS = "success"
    ERROR = "error"
    BUDGET = "budget"
    MAX_STEPS = "max_steps"


@dataclass(frozen=True)
class TokenUsage:
    """一次运行的模型用量纯数据（五项指标）。"""

    input_tokens: int
    output_tokens: int
    total_tokens: int
    cached_tokens: int
    cache_hit_available: bool


@dataclass(frozen=True)
class ToolUsage:
    """按工具名汇总的输入 token 与调用次数。"""

    input_tokens: int
    calls: int


@dataclass(frozen=True)
class ContextUsage:
    """一次运行的输入 token 分布与摘要次数。"""

    categories: dict[str, int]
    tools: dict[str, ToolUsage]
    summary_calls: int


@dataclass(frozen=True)
class ToolOutcome:
    """同一 (工具名, 执行状态, 失败原因) 工具调用结果的聚合计数。"""

    tool_name: str
    status: ToolStatus
    failure: ToolCallFailure | None
    count: int


@dataclass(frozen=True)
class RunResult:
    """一次运行结束后的完整结果。"""

    final_text: str
    status: RunStatus
    steps: int
    duration_seconds: float
    usage: TokenUsage
    context_usage: ContextUsage
    tool_outcomes: tuple[ToolOutcome, ...] = ()


__all__ = [
    "ContextUsage",
    "RunResult",
    "RunStatus",
    "TokenUsage",
    "ToolOutcome",
    "ToolUsage",
]
