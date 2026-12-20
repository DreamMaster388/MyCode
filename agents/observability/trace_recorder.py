"""TraceRecorder - 把运行事件映射成既有 trace 事件名与 payload。

由调用方装配进 `CodeAgent` 的 listeners；本身不写会话起始事件、不做 Trace 收尾，
二者仍归构造 `TraceLogger` 的调用方。
"""

from __future__ import annotations

from typing import Any

from ..agent.event import (
    AgentEvent,
    AgentFinished,
    LLMFinished,
    SummaryFinished,
    ToolCallFinished,
    ToolCallStarted,
)
from .trace_logger import TraceLogger


class TraceRecorder:
    """持有 TraceLogger 的事件监听者，负责事件到 trace payload 的映射。"""

    def __init__(self, trace_logger: TraceLogger):
        self.trace_logger = trace_logger

    def __call__(self, event: AgentEvent) -> None:
        if isinstance(event, LLMFinished):
            self._log(
                event,
                "model_output",
                {
                    "content": event.response.content or "",
                    "tool_calls": len(event.response.tool_calls or []),
                    "usage": event.response.usage or {},
                    "reasoning_content": event.response.reasoning_content,
                },
            )
        elif isinstance(event, SummaryFinished):
            outcome = event.outcome
            self._log(
                event,
                "summary",
                {
                    "mode": outcome.mode,
                    "degraded": outcome.degraded,
                    "error": outcome.error,
                    "usage": outcome.usage,
                    "latency_ms": outcome.latency_ms,
                    "content": outcome.message.content,
                },
            )
        elif isinstance(event, ToolCallStarted):
            self._log(
                event,
                "tool_call",
                {
                    "tool_name": event.tool_name,
                    "tool_call_id": event.tool_call_id,
                    "args": event.args,
                },
            )
        elif isinstance(event, ToolCallFinished):
            self._log(
                event,
                "tool_result",
                {
                    "tool_name": event.tool_name,
                    "tool_call_id": event.tool_call_id,
                    "result": event.result.model_text,
                },
            )
        elif isinstance(event, AgentFinished):
            result = event.result
            self._log(
                event,
                "session_end",
                {
                    "duration": result.duration_seconds,
                    "total_steps": result.steps,
                    "total_tokens": result.usage.total_tokens,
                    "input_tokens": result.usage.input_tokens,
                    "output_tokens": result.usage.output_tokens,
                    "cached_tokens": result.usage.cached_tokens,
                    "status": result.status.value,
                },
            )

    def _log(self, event: Any, name: str, payload: dict[str, Any]) -> None:
        payload = dict(payload)
        payload["run_index"] = event.run_index
        self.trace_logger.log_event(name, payload, step=event.step)


__all__ = ["TraceRecorder"]
