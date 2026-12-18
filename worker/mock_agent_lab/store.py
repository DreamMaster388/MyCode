"""mock AgentLab 的内存任务表与租约。"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class MockTaskError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class MockSettings:
    results_dir: Path
    lease_seconds: float = 60.0
    claim_poll_timeout: float = 30.0
    auto_chain: bool = True


@dataclass
class MockTask:
    task_id: str
    agent_config_id: str
    executor: str
    payload: dict[str, Any]
    status: str = "pending"
    worker_id: str | None = None
    lease_until: float = 0.0
    heartbeat_count: int = 0
    result: dict[str, Any] | None = None
    completed_status: str | None = None
    created_at: float = field(default_factory=time.monotonic)
    judge_task_id: str | None = None

    def envelope(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent_config_id": self.agent_config_id,
            "executor": self.executor,
            "payload": self.payload,
            "lease_seconds": 0.0,
        }


class TaskStore:
    def __init__(self, settings: MockSettings) -> None:
        self.settings = settings
        self.settings.results_dir = Path(self.settings.results_dir)
        self.settings.results_dir.mkdir(parents=True, exist_ok=True)
        self._tasks: dict[str, MockTask] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ seed --

    def submit(
        self,
        *,
        agent_config_id: str,
        executor: str,
        payload: dict[str, Any],
    ) -> str:
        with self._lock:
            return self._submit_locked(agent_config_id, executor, payload)

    def _submit_locked(
        self,
        agent_config_id: str,
        executor: str,
        payload: dict[str, Any],
    ) -> str:
        task_id = uuid.uuid4().hex
        self._tasks[task_id] = MockTask(
            task_id=task_id,
            agent_config_id=agent_config_id,
            executor=executor,
            payload=payload,
        )
        return task_id

    def get(self, task_id: str) -> MockTask | None:
        with self._lock:
            return self._tasks.get(task_id)

    # ---------------------------------------------------------------- worker --

    def claim(self, worker_id: str, executors: Iterable[str]) -> dict[str, Any] | None:
        allowed = set(executors)
        now = time.monotonic()
        with self._lock:
            self._expire_locked(now)
            for task in self._tasks.values():
                if task.status != "pending" or task.executor not in allowed:
                    continue
                task.status = "running"
                task.worker_id = worker_id
                task.lease_until = now + self.settings.lease_seconds
                envelope = task.envelope()
                envelope["lease_seconds"] = self.settings.lease_seconds
                return envelope
        return None

    def heartbeat(self, task_id: str, worker_id: str) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._expire_locked(now)
            task = self._require(task_id)
            self._require_owner(task, worker_id)
            if task.status != "running":
                raise MockTaskError(410, "任务租约已失效")
            task.lease_until = now + self.settings.lease_seconds
            task.heartbeat_count += 1
            return {"lease_seconds": self.settings.lease_seconds}

    def complete(
        self,
        task_id: str,
        worker_id: str,
        status: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._expire_locked(now)
            task = self._require(task_id)
            if task.status == "completed":
                return {"accepted": True}
            self._require_owner(task, worker_id)
            if task.status != "running":
                raise MockTaskError(410, "任务租约已失效")
            task.status = "completed"
            task.completed_status = status
            task.result = result
            self._persist_locked(task)
            if (
                self.settings.auto_chain
                and task.executor == "swebench_generate"
                and status == "ok"
                and task.judge_task_id is None
            ):
                judge_payload = dict(task.payload)
                judge_payload["model_patch"] = str(result.get("model_patch") or "")
                task.judge_task_id = self._submit_locked(
                    task.agent_config_id,
                    "swebench_judge",
                    judge_payload,
                )
                self._persist_locked(task)
            return {"accepted": True, "judge_task_id": task.judge_task_id}

    # ------------------------------------------------------------- internals --

    def _require(self, task_id: str) -> MockTask:
        task = self._tasks.get(task_id)
        if task is None:
            raise MockTaskError(404, "任务不存在")
        return task

    def _require_owner(self, task: MockTask, worker_id: str) -> None:
        if task.worker_id is not None and task.worker_id != worker_id:
            raise MockTaskError(409, "任务不属于该 worker")

    def _expire_locked(self, now: float) -> None:
        for task in self._tasks.values():
            if task.status == "running" and task.lease_until <= now:
                task.status = "expired"
                self._persist_locked(task)

    def _persist_locked(self, task: MockTask) -> None:
        record = {
            "task_id": task.task_id,
            "agent_config_id": task.agent_config_id,
            "executor": task.executor,
            "worker_id": task.worker_id,
            "status": task.completed_status or task.status,
            "result": task.result or {},
            "heartbeat_count": task.heartbeat_count,
            "judge_task_id": task.judge_task_id,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        path = self.settings.results_dir / f"{task.task_id}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = ["MockSettings", "MockTask", "MockTaskError", "TaskStore"]
