"""运行用量与运行结果。

运行级状态与结果：每次 stream_run 新建 RunUsage，按调用顺序登记主循环、摘要、收尾的调用 usage；
运行结束时构造一次 RunResult 作为对外结果。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class RunStatus(str, Enum):
    """一次运行的结束原因；值即既有 session_end 使用的字符串。"""

    SUCCESS = "success"
    ERROR = "error"
    BUDGET = "budget"
    MAX_STEPS = "max_steps"


@dataclass(frozen=True)
class RunResult:
    """一次运行结束后的完整结果。"""

    final_text: str
    status: RunStatus
    steps: int
    duration_seconds: float
    usage: RunUsage
    context_usage: dict[str, Any]


class RunUsage:
    """一次 run 的用量累计。

    ``record(None)`` 表示没有发生真实调用（整条跳过）；
    ``record({})`` 表示调用发生了但供应商没回 usage（token 记 0，缓存可用性置否）。
    """

    def __init__(self) -> None:
        self._input_tokens = 0
        self._output_tokens = 0
        self._total_tokens = 0
        self._cached_tokens = 0
        self._cache_available = True
        self._usage_rounds = 0

    def record(self, usage: dict[str, Any] | None) -> None:
        """把一次模型调用的 usage 计入本次 run。"""
        if usage is None:
            return
        if not usage:
            self._cache_available = False
            return
        self._usage_rounds += 1
        self._total_tokens += usage.get("total_tokens", 0) or 0
        self._input_tokens += usage.get("input_tokens", 0) or 0
        self._output_tokens += usage.get("output_tokens", 0) or 0
        self._cached_tokens += usage.get("cache_hit_tokens", 0) or 0
        if not usage.get("cache_hit_available", False):
            self._cache_available = False

    @property
    def input_tokens(self) -> int:
        return self._input_tokens

    @property
    def output_tokens(self) -> int:
        return self._output_tokens

    @property
    def total_tokens(self) -> int:
        return self._total_tokens

    @property
    def cached_tokens(self) -> int:
        return self._cached_tokens

    @property
    def cache_hit_available(self) -> bool:
        """没有任何一轮带 usage，或某一轮缺缓存字段，都视为不可用。"""
        return bool(self._cache_available and self._usage_rounds > 0)


__all__ = ["RunResult", "RunStatus", "RunUsage"]
