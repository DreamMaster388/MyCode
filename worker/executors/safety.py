"""安全评测执行器占位；本轮不注册、不启用。"""

from __future__ import annotations

from typing import Any

from .base import Executor


class SafetyExecutor(Executor):
    kind = "safety"

    def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("safety 执行器尚未实现")


__all__ = ["SafetyExecutor"]
