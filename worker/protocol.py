"""worker 与 AgentLab 之间的协议对象与错误类型。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

ResultStatus = Literal["ok", "error"]


@dataclass(frozen=True)
class Task:
    """平台下发的一条单实例任务。"""

    task_id: str
    agent_config_id: str
    executor: str
    payload: dict[str, Any]
    lease_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent_config_id": self.agent_config_id,
            "executor": self.executor,
            "payload": self.payload,
            "lease_seconds": self.lease_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        return cls(
            task_id=str(data["task_id"]),
            agent_config_id=str(data["agent_config_id"]),
            executor=str(data["executor"]),
            payload=dict(data.get("payload") or {}),
            lease_seconds=float(data.get("lease_seconds", 0.0) or 0.0),
        )


@dataclass(frozen=True)
class ClaimRequest:
    worker_id: str
    executors: Sequence[str]

    def to_dict(self) -> dict[str, Any]:
        return {"worker_id": self.worker_id, "executors": list(self.executors)}


@dataclass(frozen=True)
class HeartbeatRequest:
    worker_id: str

    def to_dict(self) -> dict[str, Any]:
        return {"worker_id": self.worker_id}


@dataclass(frozen=True)
class CompleteRequest:
    worker_id: str
    status: ResultStatus
    result: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "worker_id": self.worker_id,
            "status": self.status,
            "result": self.result,
        }


class AgentLabError(RuntimeError):
    """平台交互失败；retryable 决定 worker 是否退避重试。"""

    retryable = False
    status_code: int | None = None

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class AgentLabUnavailable(AgentLabError):
    """网络错误或平台 5xx；可重试。"""

    retryable = True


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
    "AgentLabLeaseLost",
    "AgentLabNotFound",
    "AgentLabUnavailable",
    "ClaimRequest",
    "CompleteRequest",
    "HeartbeatRequest",
    "ResultStatus",
    "Task",
]
