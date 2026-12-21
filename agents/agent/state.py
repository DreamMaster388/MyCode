"""RunState - 一次 run 的事件事实累计者。

每次 run 新建独立实例，作为运行事件的第一个消费者：按事件类型模式匹配分发，
只累计基础事实（模型用量、输入 token 归因、工具请求次数、摘要次数、工具结果计数），
可推导的统计指标不重复维护。运行结束由 `snapshot()` 复制出冻结的 `RunResult`。
"""

from __future__ import annotations

from typing import Any

from ..context.attribution import CATEGORY_KEYS
from ..tools.response import ToolStatus
from ..tools.result import ToolCallFailure
from .event import (
    AgentEvent,
    LLMFinished,
    SummaryFinished,
    ToolCallFinished,
)
from .run import (
    ContextUsage,
    RunResult,
    RunStatus,
    TokenUsage,
    ToolOutcome,
    ToolUsage,
)


def _prompt_tokens(usage: dict[str, Any] | None) -> int:
    """摘要输入 token：优先 prompt_tokens，缺失时回退 input_tokens。"""
    if not usage:
        return 0
    value = usage.get("prompt_tokens")
    if not isinstance(value, int):
        value = usage.get("input_tokens")
    return value if isinstance(value, int) and value > 0 else 0


class RunState:
    """一次 run 的基础事实累计器。"""

    def __init__(self) -> None:
        self._input_tokens = 0
        self._output_tokens = 0
        self._total_tokens = 0
        self._cached_tokens = 0
        self._cache_available = True
        self._usage_rounds = 0
        self._categories: dict[str, int] = {key: 0 for key in CATEGORY_KEYS}
        self._tool_input_tokens: dict[str, int] = {}
        self._tool_calls: dict[str, int] = {}
        self._summary_calls = 0
        self._outcomes: dict[tuple[str, ToolStatus, ToolCallFailure | None], int] = {}

    @property
    def total_tokens(self) -> int:
        """累计的模型总量，供运行期预算判断。"""
        return self._total_tokens

    def __call__(self, event: AgentEvent) -> None:
        """消费一个运行事件：只处理模型完成、摘要完成、工具调用完成。"""
        match event:
            case LLMFinished():
                self._on_llm_finished(event)
            case SummaryFinished():
                self._on_summary_finished(event)
            case ToolCallFinished():
                self._on_tool_finished(event)

    # ------------- 事件处理 -------------
    def _on_llm_finished(self, event: LLMFinished) -> None:
        self._record_usage(event.response.usage)
        attribution = event.attribution
        for key, value in attribution.categories.items():
            if key in self._categories:
                self._categories[key] += value
        for name, tokens in attribution.tools.items():
            if tokens > 0:
                key = name or "unknown"
                self._tool_input_tokens[key] = self._tool_input_tokens.get(key, 0) + tokens
        if event.phase == "main":
            for tool_call in event.response.tool_calls or []:
                name = tool_call.name or "unknown"
                self._tool_calls[name] = self._tool_calls.get(name, 0) + 1

    def _on_summary_finished(self, event: SummaryFinished) -> None:
        usage = event.outcome.usage
        self._summary_calls += 1
        self._record_usage(usage)
        prompt_tokens = _prompt_tokens(usage)
        if prompt_tokens:
            self._categories["summary_call"] += prompt_tokens

    def _on_tool_finished(self, event: ToolCallFinished) -> None:
        result = event.result
        key = (event.tool_name, result.status, result.failure)
        self._outcomes[key] = self._outcomes.get(key, 0) + 1

    def _record_usage(self, usage: dict[str, Any] | None) -> None:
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

    # ------------- 快照 -------------
    def snapshot(
        self,
        *,
        final_text: str,
        status: RunStatus,
        steps: int,
        duration_seconds: float,
    ) -> RunResult:
        """复制当前状态生成冻结的运行结果。"""
        usage = TokenUsage(
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            total_tokens=self._total_tokens,
            cached_tokens=self._cached_tokens,
            cache_hit_available=bool(self._cache_available and self._usage_rounds > 0),
        )
        names = list(dict.fromkeys([*self._tool_input_tokens, *self._tool_calls]))
        tools = {
            name: ToolUsage(
                input_tokens=self._tool_input_tokens.get(name, 0),
                calls=self._tool_calls.get(name, 0),
            )
            for name in names
        }
        context_usage = ContextUsage(
            categories=dict(self._categories),
            tools=tools,
            summary_calls=self._summary_calls,
        )
        outcomes = tuple(
            ToolOutcome(tool_name=name, status=status, failure=failure, count=count)
            for (name, status, failure), count in self._outcomes.items()
        )
        return RunResult(
            final_text=final_text,
            status=status,
            steps=steps,
            duration_seconds=duration_seconds,
            usage=usage,
            context_usage=context_usage,
            tool_outcomes=outcomes,
        )


__all__ = ["RunState"]
