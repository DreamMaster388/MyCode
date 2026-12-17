"""worker 主循环：claim → 执行 → 心跳 → complete。"""

from __future__ import annotations

import logging
import signal
import threading
import time
from typing import Any, Callable

from .client import AgentLabClient
from .config import WorkerConfig
from .executors.base import ExecutorRegistry
from .heartbeat import Heartbeat
from .protocol import AgentLabError, AgentLabUnavailable, Task

logger = logging.getLogger("worker.runtime")

COMPLETE_ATTEMPTS = 3
COMPLETE_RETRY_DELAY = 1.0


class WorkerFatalError(RuntimeError):
    """不可恢复的平台交互错误；worker 应以非零退出。"""


class TaskTimeout(TimeoutError):
    """执行器超过 worker.task_timeout。"""


class WorkerRuntime:
    def __init__(
        self,
        client: AgentLabClient,
        registry: ExecutorRegistry,
        config: WorkerConfig,
        *,
        complete_attempts: int = COMPLETE_ATTEMPTS,
        retry_delay: float = COMPLETE_RETRY_DELAY,
    ) -> None:
        self._client = client
        self._registry = registry
        self._config = config
        self._complete_attempts = complete_attempts
        self._retry_delay = retry_delay

    # ----------------------------------------------------------------- loop --

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        stop = stop_event or threading.Event()
        while not stop.is_set():
            try:
                claimed = self.run_once()
            except AgentLabUnavailable as exc:
                logger.warning("领取任务暂不可用: %s", exc)
                stop.wait(self._config.platform.poll_interval)
                continue
            except AgentLabError as exc:
                raise WorkerFatalError(f"领取任务失败: {exc}") from exc
            if not claimed:
                stop.wait(self._config.platform.poll_interval)

    def run_once(self) -> bool:
        task = self._client.claim(
            self._config.platform.worker_id,
            self._registry.kinds,
            poll_timeout=self._config.platform.claim_poll_timeout,
        )
        if task is None:
            return False
        self._execute(task)
        return True

    # -------------------------------------------------------------- execute --

    def _execute(self, task: Task) -> None:
        logger.info(
            "任务 %s 开始: executor=%s agent_config_id=%s",
            task.task_id,
            task.executor,
            task.agent_config_id,
        )
        heartbeat = Heartbeat(
            self._client,
            self._config.platform.worker_id,
            task.task_id,
            interval=self._config.platform.heartbeat_interval,
        )
        heartbeat.start()
        try:
            try:
                result = self._run_with_timeout(
                    lambda: self._registry.execute(task.executor, task.payload)
                )
            except Exception as exc:  # noqa: BLE001 - 单任务失败必须回传
                logger.exception("任务 %s 执行失败", task.task_id)
                result = {
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
        finally:
            heartbeat.stop()

        result["agent_config_id"] = task.agent_config_id
        status = result.get("status")
        if status not in ("ok", "error"):
            status = "error"
            result["status"] = status
            result.setdefault("error", "执行器返回了未知状态")
        self._complete_with_retry(task, status, result)

    def _run_with_timeout(self, call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """在主线程用 SIGALRM 兜底 task_timeout；子线程测试环境跳过。"""
        timeout = self._config.task_timeout
        if timeout <= 0 or threading.current_thread() is not threading.main_thread():
            return call()

        def _handler(signum, frame):
            raise TaskTimeout(f"任务超时（{timeout}s）")

        previous = signal.signal(signal.SIGALRM, _handler)
        signal.setitimer(signal.ITIMER_REAL, float(timeout))
        try:
            return call()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def _complete_with_retry(
        self,
        task: Task,
        status: str,
        result: dict[str, Any],
    ) -> None:
        for attempt in range(1, self._complete_attempts + 1):
            try:
                self._client.complete(
                    task.task_id,
                    self._config.platform.worker_id,
                    status,  # type: ignore[arg-type]
                    result,
                )
                return
            except AgentLabUnavailable as exc:
                if attempt >= self._complete_attempts:
                    raise WorkerFatalError(
                        f"任务 {task.task_id} 提交失败: {exc}"
                    ) from exc
                delay = self._retry_delay * (2 ** (attempt - 1))
                logger.warning(
                    "任务 %s 提交失败（第 %s 次）: %s",
                    task.task_id,
                    attempt,
                    exc,
                )
                if delay:
                    time.sleep(delay)
            except AgentLabError as exc:
                raise WorkerFatalError(f"任务 {task.task_id} 提交被拒绝: {exc}") from exc


__all__ = ["TaskTimeout", "WorkerFatalError", "WorkerRuntime"]
