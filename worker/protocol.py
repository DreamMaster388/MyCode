"""worker 与 AgentLab 之间的协议对象与错误类型。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

ResultStatus = Literal["ok", "error"]
DEFAULT_WAIT_SECONDS = 30.0


@dataclass(frozen=True)
class Task:
    """平台下发的一条单实例任务。"""

    task_id: str
    agent_config_id: str | None
    executor: str
    payload: dict[str, Any]
    attempt: int
    lease_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent_config_id": self.agent_config_id,
            "executor": self.executor,
            "payload": self.payload,
            "attempt": self.attempt,
            "lease_seconds": self.lease_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        attempt = int(data["attempt"])
        if attempt < 1:
            raise ValueError("attempt 必须大于 0")
        raw_config_id = data["agent_config_id"]
        return cls(
            task_id=str(data["task_id"]),
            agent_config_id=None if raw_config_id is None else str(raw_config_id),
            executor=str(data["executor"]),
            payload=dict(data.get("payload") or {}),
            attempt=attempt,
            lease_seconds=float(data.get("lease_seconds", 0.0) or 0.0),
        )


@dataclass(frozen=True)
class ClaimRequest:
    worker_id: str
    executors: Sequence[str]
    wait_seconds: float = DEFAULT_WAIT_SECONDS

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "executors": list(self.executors),
            "wait_seconds": self.wait_seconds,
        }


@dataclass(frozen=True)
class HeartbeatRequest:
    worker_id: str
    attempt: int

    def to_dict(self) -> dict[str, Any]:
        return {"worker_id": self.worker_id, "attempt": self.attempt}


@dataclass(frozen=True)
class CompleteRequest:
    worker_id: str
    attempt: int
    status: ResultStatus
    result: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "attempt": self.attempt,
            "status": self.status,
            "result": self.result,
        }


class AgentLabError(RuntimeError):
    """平台交互失败；retryable 决定 worker 是否退避重试。"""

    retryable = False
    status_code: int | None = None

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class AgentLabUnavailable(AgentLabError):
    """网络错误或平台 5xx；可重试。"""

    retryable = True


class AgentLabInternalError(AgentLabError):
    """平台 500：平台缺陷，重试无意义。"""

    status_code = 500


class AgentLabBadRequest(AgentLabError):
    """平台返回的 4xx，重试无意义。"""


class AgentLabNotFound(AgentLabError):
    status_code = 404


class AgentLabConflict(AgentLabError):
    status_code = 409


class AgentLabLeaseLost(AgentLabError):
    status_code = 410


__all__ = [
    "AgentLabBadRequest",
    "AgentLabConflict",
    "AgentLabError",
    "AgentLabInternalError",
    "AgentLabLeaseLost",
    "AgentLabNotFound",
    "AgentLabUnavailable",
    "ClaimRequest",
    "CompleteRequest",
    "DEFAULT_WAIT_SECONDS",
    "HeartbeatRequest",
    "ResultStatus",
    "Task",
]
