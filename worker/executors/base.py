"""执行器接口与注册表。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any, ClassVar


class Executor(ABC):
    """按任务类型执行的单元；返回带 status 的结果字典。"""

    kind: ClassVar[str]

    @abstractmethod
    def run(self, payload: dict[str, Any]) -> dict[str, Any]:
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

    def execute(self, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        executor = self._executors.get(kind)
        if executor is None:
            raise UnsupportedExecutor(f"不支持的执行器: {kind}")
        result = executor.run(dict(payload))
        if not isinstance(result, dict):
            raise TypeError("执行器结果必须是 dict")
        if result.get("status") not in ("ok", "error"):
            raise ValueError("执行器结果缺少合法 status")
        return result


__all__ = ["Executor", "ExecutorRegistry", "UnsupportedExecutor"]
