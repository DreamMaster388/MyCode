"""SWE-bench 补丁生成执行器：薄适配现有单实例生成入口。"""

from __future__ import annotations

from typing import Any

from agents.core.app_config import Config
from eval.container_runner import run_task

from .base import Executor


class SwebenchGenerateExecutor(Executor):
    kind = "swebench_generate"

    def __init__(self, agent_config: Config) -> None:
        self._agent_config = agent_config

    def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        return run_task(self._agent_config, dict(payload))


__all__ = ["SwebenchGenerateExecutor"]
