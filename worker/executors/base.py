"""执行器接口与注册表。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

from agents.core.app_config import Config


@dataclass(frozen=True)
class ExecutionResult:
    """执行器结果：任务状态与执行器产出的结果体。"""

    status: Literal["ok", "error"]
    result: dict[str, Any]


class Executor(ABC):
    """按任务类型执行的单元；返回状态与结果体分离的执行结果。"""

    kind: ClassVar[str]
    requires_agent_config: ClassVar[bool] = False

    @abstractmethod
    def run(
        self,
        payload: dict[str, Any],
        agent_config: Config | None = None,
    ) -> ExecutionResult:
        raise NotImplementedError


class UnsupportedExecutor(RuntimeError):
    pass


class ExecutorRegistry:
    def __init__(self, executors: Iterable[Executor]) -> None:
        items: dict[str, Executor] = {}
        for executor in executors:
            if executor.kind in items:
                raise ValueError(f"执行器重复注册: {executor.kind}")
            items[executor.kind] = executor
        self._executors = items

    @property
    def kinds(self) -> list[str]:
        return list(self._executors)

    def requires_agent_config(self, kind: str) -> bool:
        executor = self._executors.get(kind)
        return executor is not None and executor.requires_agent_config

    def execute(
        self,
        kind: str,
        payload: dict[str, Any],
        agent_config: Config | None = None,
    ) -> ExecutionResult:
        executor = self._executors.get(kind)
        if executor is None:
            raise UnsupportedExecutor(f"不支持的执行器: {kind}")
        if executor.requires_agent_config and agent_config is None:
            raise ValueError("执行器需要 agent 配置")
        result = executor.run(dict(payload), agent_config)
        if not isinstance(result, ExecutionResult):
            raise TypeError("执行器结果必须是 ExecutionResult")
        if result.status not in ("ok", "error"):
            raise ValueError("执行器结果缺少合法 status")
        if not isinstance(result.result, dict):
            raise TypeError("执行器结果体必须是 dict")
        return result


__all__ = ["ExecutionResult", "Executor", "ExecutorRegistry", "UnsupportedExecutor"]
