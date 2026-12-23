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

from .schema import validate_task_payload


class MockTaskError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class MockSettings:
    results_dir: Path
    lease_seconds: float = 60.0
    auto_chain: bool = True


@dataclass
class MockTask:
    task_id: str
    agent_config_id: str | None
    executor: str
    payload: dict[str, Any]
    attempt: int = 0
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
            "attempt": self.attempt,
            "lease_seconds": 0.0,
        }


class TaskStore:
    def __init__(self, settings: MockSettings) -> None:
        self.settings = settings
        self.settings.results_dir = Path(self.settings.results_dir)
        self.settings.results_dir.mkdir(parents=True, exist_ok=True)
        self._tasks: dict[str, MockTask] = {}
        self._agent_configs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ seed --

    def submit(
        self,
        *,
        agent_config_id: str | None,
        executor: str,
        payload: dict[str, Any],
    ) -> str:
        with self._lock:
            return self._submit_locked(agent_config_id, executor, payload)

    def _submit_locked(
        self,
        agent_config_id: str | None,
        executor: str,
        payload: dict[str, Any],
    ) -> str:
        validate_task_payload(executor, payload)
        if executor == "swebench_generate":
            if not isinstance(agent_config_id, str) or not agent_config_id.strip():
                raise ValueError("生成任务必须有非空 agent_config_id")
        elif agent_config_id is not None:
            raise ValueError("判分任务的 agent_config_id 必须为 null")
        task_id = str(uuid.uuid4())
        self._tasks[task_id] = MockTask(
            task_id=task_id,
            agent_config_id=agent_config_id,
            executor=executor,
            payload=dict(payload),
        )
        return task_id

    # --------------------------------------------------------------- configs --

    def register_agent_config(self, agent_config_id: str, config: dict[str, Any]) -> None:
        if not isinstance(agent_config_id, str) or not agent_config_id.strip():
            raise ValueError("agent 配置编号必须是非空字符串")
        if not isinstance(config, dict):
            raise ValueError("agent 配置内容必须是对象")
        with self._lock:
            self._agent_configs[agent_config_id] = config

    def get_agent_config(self, agent_config_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._agent_configs.get(agent_config_id)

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
                if (
                    task.status not in ("pending", "expired")
                    or task.attempt >= 3
                    or task.executor not in allowed
                ):
                    continue
                task.status = "claimed"
                task.attempt += 1
                task.worker_id = worker_id
                task.lease_until = now + self.settings.lease_seconds
                envelope = task.envelope()
                envelope["lease_seconds"] = self.settings.lease_seconds
                return envelope
        return None

    def heartbeat(self, task_id: str, worker_id: str, attempt: int) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._expire_locked(now)
            task = self._require(task_id)
            if task.status != "claimed":
                raise MockTaskError(410, "任务租约已失效")
            self._require_holder(task, worker_id, attempt)
            task.lease_until = now + self.settings.lease_seconds
            task.heartbeat_count += 1
            return {"lease_seconds": self.settings.lease_seconds}

    def complete(
        self,
        task_id: str,
        worker_id: str,
        attempt: int,
        status: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._expire_locked(now)
            task = self._require(task_id)
            if task.status in ("succeeded", "failed"):
                if attempt == task.attempt and worker_id == task.worker_id:
                    return {"accepted": True, "judge_task_id": task.judge_task_id}
                raise MockTaskError(410, "任务租约已失效")
            if task.status != "claimed":
                raise MockTaskError(410, "任务租约已失效")
            self._require_holder(task, worker_id, attempt)
            self._validate_result(task, status, result)

            task.status = "succeeded" if status == "ok" else "failed"
            task.completed_status = status
            task.result = result
            if (
                self.settings.auto_chain
                and task.executor == "swebench_generate"
                and status == "ok"
                and task.judge_task_id is None
            ):
                judge_payload = dict(task.payload)
                judge_payload["model_patch"] = result["model_patch"]
                task.judge_task_id = self._submit_locked(
                    None,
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

    def _require_holder(self, task: MockTask, worker_id: str, attempt: int) -> None:
        if attempt < task.attempt:
            raise MockTaskError(410, "任务租约已失效")
        if attempt > task.attempt:
            raise MockTaskError(409, "执行编号冲突")
        if task.worker_id != worker_id:
            raise MockTaskError(409, "任务不属于该 worker")

    def _validate_result(
        self,
        task: MockTask,
        status: str,
        result: dict[str, Any],
    ) -> None:
        if task.executor not in ("swebench_generate", "swebench_judge"):
            raise MockTaskError(500, "该执行器没有结果校验器")
        instance_id = result.get("instance_id")
        if not isinstance(instance_id, str) or not instance_id:
            raise MockTaskError(400, "result.instance_id 必须是非空字符串")
        if instance_id != task.payload.get("instance_id"):
            raise MockTaskError(400, "result.instance_id 与任务载荷不一致")
        if status != "ok":
            return
        if task.executor == "swebench_generate":
            if not isinstance(result.get("model_patch"), str):
                raise MockTaskError(400, "生成成功结果必须包含字符串 model_patch")
        elif not isinstance(result.get("resolved"), bool):
            raise MockTaskError(400, "判分成功结果必须包含布尔 resolved")

    def _expire_locked(self, now: float) -> None:
        for task in self._tasks.values():
            if task.status == "claimed" and task.lease_until <= now:
                task.status = "exhausted" if task.attempt >= 3 else "expired"
                self._persist_locked(task)

    def _persist_locked(self, task: MockTask) -> None:
        record = {
            "task_id": task.task_id,
            "agent_config_id": task.agent_config_id,
            "executor": task.executor,
            "worker_id": task.worker_id,
            "status": task.completed_status or task.status,
            "attempt": task.attempt,
            "result": task.result or {},
            "heartbeat_count": task.heartbeat_count,
            "judge_task_id": task.judge_task_id,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }
        path = self.settings.results_dir / f"{task.task_id}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


__all__ = ["MockSettings", "MockTask", "MockTaskError", "TaskStore"]
