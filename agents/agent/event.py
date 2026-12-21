"""运行事件：CodeAgent 在运行过程中产出的合法事件集合。

每条事件都是冻结 dataclass，显式带三个公共字段：`run_index`（agent 自增的运行序号，
每次运行递增）、`step`（当前步）与 `timestamp`。业务字段只携带结果对象，不另造类型或字典。
`AgentEvent` 只是供类型标注用的联合类型别名，没有基类。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..context.attribution import InputAttribution
from ..context.summary import SummaryOutcome
from ..core.llm_response import LLMResponse
from ..tools.result import ToolCallResult
from .run import RunResult

DeltaKind = Literal["thinking", "content"]
LLMPhase = Literal["main", "conclude"]


@dataclass(frozen=True)
class LLMDelta:
    """一次流式模型的增量切片，`kind` 区分思考与正文。"""

    run_index: int
    step: int
    timestamp: float
    kind: DeltaKind
    text: str


@dataclass(frozen=True)
class LLMFinished:
    """一次模型调用的完整结果：主循环与收尾共用同一事件。"""

    run_index: int
    step: int
    timestamp: float
    phase: LLMPhase
    response: LLMResponse
    attribution: InputAttribution


@dataclass(frozen=True)
class SummaryFinished:
    """一次摘要生成的完整结果。"""

    run_index: int
    step: int
    timestamp: float
    outcome: SummaryOutcome


@dataclass(frozen=True)
class ToolCallStarted:
    """一次工具调用发起前的事件，携带入参原文。"""

    run_index: int
    step: int
    timestamp: float
    tool_call_id: str
    tool_name: str
    args: str


@dataclass(frozen=True)
class ToolCallFinished:
    """一次工具调用完成后的事件，携带结构化调用结果。"""

    run_index: int
    step: int
    timestamp: float
    tool_call_id: str
    tool_name: str
    result: ToolCallResult


@dataclass(frozen=True)
class ErrorOccurred:
    """运行中的错误事件（当前为模型调用失败）。"""

    run_index: int
    step: int
    timestamp: float
    message: str


@dataclass(frozen=True)
class AgentFinished:
    """一次运行结束的事件，一次运行只发一条。"""

    run_index: int
    step: int
    timestamp: float
    result: RunResult


AgentEvent = (
    LLMDelta
    | LLMFinished
    | SummaryFinished
    | ToolCallStarted
    | ToolCallFinished
    | ErrorOccurred
    | AgentFinished
)


__all__ = [
    "AgentEvent",
    "AgentFinished",
    "DeltaKind",
    "ErrorOccurred",
    "LLMDelta",
    "LLMFinished",
    "LLMPhase",
    "SummaryFinished",
    "ToolCallFinished",
    "ToolCallStarted",
]
