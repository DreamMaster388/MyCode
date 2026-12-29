"""安全评测执行器占位；本轮不注册、不启用。"""

from __future__ import annotations

from typing import Any

from agents.core.app_config import Config

from .base import ExecutionResult, Executor


class SafetyExecutor(Executor):
    kind = "safety"

    def run(
        self,
        payload: dict[str, Any],
        agent_config: Config | None = None,
    ) -> ExecutionResult:
        raise NotImplementedError("safety 执行器尚未实现")


__all__ = ["SafetyExecutor"]
