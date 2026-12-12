"""按 worker 配置构造执行器。"""

from __future__ import annotations

from agents.core.app_config import Config, ConfigError

from .config import WorkerConfig
from .executors.base import Executor, ExecutorRegistry
from .executors.swebench_generate import SwebenchGenerateExecutor


def build_executors(worker: WorkerConfig, agent: Config) -> ExecutorRegistry:
    executors: list[Executor] = []
    if worker.executors.swebench_generate.enabled:
        executors.append(SwebenchGenerateExecutor(agent))

    if worker.executors.swebench_judge.enabled:
        from .executors.swebench_judge import (
            SwebenchJudgeExecutor,
            resolve_swebench_python,
        )

        python = resolve_swebench_python(
            worker.executors.swebench_judge.swebench_python
        )
        executors.append(
            SwebenchJudgeExecutor(
                config=worker.executors.swebench_judge,
                task_timeout=worker.task_timeout,
                swebench_python=python,
            )
        )

    if not executors:
        raise ConfigError("至少启用一个执行器")
    return ExecutorRegistry(executors)


__all__ = ["build_executors"]
