"""SWE-bench 补丁生成执行器：薄适配现有单实例生成入口。"""

from __future__ import annotations

from typing import Any

from agents.core.app_config import Config
from eval.container_runner import run_task

from .base import ExecutionResult, Executor


class SwebenchGenerateExecutor(Executor):
    kind = "swebench_generate"
    requires_agent_config = True

    def run(
        self,
        payload: dict[str, Any],
        agent_config: Config | None = None,
    ) -> ExecutionResult:
        if agent_config is None:
            raise ValueError("生成执行器需要 agent 配置")
        record = dict(run_task(agent_config, dict(payload)))
        status = record.pop("status", None)
        if status == "ok":
            return ExecutionResult(status="ok", result=record)
        if status == "error":
            return ExecutionResult(status="error", result=record)
        raise ValueError("执行器结果缺少合法 status")


__all__ = ["SwebenchGenerateExecutor"]
