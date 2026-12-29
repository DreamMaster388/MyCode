"""worker 主循环：claim → 执行 → 心跳 → complete。"""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable
from typing import Any

from agents.core.app_config import Config, ConfigError

from .agent_config import build_agent_config
from .client import AgentLabClient
from .config import WorkerConfig
from .executors.base import ExecutionResult, ExecutorRegistry
from .heartbeat import Heartbeat
from .protocol import AgentLabError, AgentLabLeaseLost, AgentLabUnavailable, Task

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
            wait_seconds=self._config.platform.wait_seconds,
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
            task.attempt,
            interval=self._config.platform.heartbeat_interval,
        )
        heartbeat.start()
        try:
            outcome = self._produce_outcome(task, heartbeat)
        finally:
            heartbeat.stop()

        if outcome is None:
            logger.warning("任务 %s 等待配置时心跳失效，放弃执行", task.task_id)
            return
        if heartbeat.lost.is_set():
            logger.warning("任务 %s 心跳已失效，丢弃执行结果", task.task_id)
            return

        result = dict(outcome.result)
        if outcome.status == "error":
            instance_id = task.payload.get("instance_id")
            if isinstance(instance_id, str) and instance_id and not result.get("instance_id"):
                result["instance_id"] = instance_id
        self._complete_with_retry(task, outcome.status, result)

    def _produce_outcome(
        self,
        task: Task,
        heartbeat: Heartbeat,
    ) -> ExecutionResult | None:
        agent_config: Config | None = None
        if self._registry.requires_agent_config(task.executor):
            resolved = self._resolve_agent_config(task, heartbeat)
            if resolved is None:
                return None
            if isinstance(resolved, str):
                return self._failure(task, f"agent 配置无效: {resolved}")
            agent_config = resolved
            if heartbeat.lost.is_set():
                return None
        try:
            return self._run_with_timeout(
                lambda: self._registry.execute(task.executor, task.payload, agent_config)
            )
        except Exception as exc:  # noqa: BLE001 - 单任务失败必须回传
            logger.exception("任务 %s 执行失败", task.task_id)
            return self._failure(task, f"{type(exc).__name__}: {exc}")

    def _resolve_agent_config(
        self,
        task: Task,
        heartbeat: Heartbeat,
    ) -> Config | str | None:
        config_id = task.agent_config_id
        if not isinstance(config_id, str) or not config_id.strip():
            return "任务缺少 agent_config_id"
        delay = self._retry_delay
        while not heartbeat.lost.is_set():
            try:
                response = self._client.get_agent_config(config_id)
            except AgentLabError as exc:
                if not self._is_retryable_config_error(exc):
                    return str(exc)
                logger.warning("任务 %s 拉取 agent 配置暂不可用: %s", task.task_id, exc)
                if heartbeat.lost.wait(delay):
                    return None
                if delay:
                    delay = min(delay * 2, 60.0)
                continue
            if heartbeat.lost.is_set():
                return None
            try:
                return build_agent_config(response, config_id, self._config)
            except ConfigError as exc:
                return str(exc)
        return None

    @staticmethod
    def _is_retryable_config_error(exc: AgentLabError) -> bool:
        return exc.retryable or (exc.status_code is not None and exc.status_code >= 500)

    @staticmethod
    def _failure(task: Task, message: str) -> ExecutionResult:
        result: dict[str, Any] = {"error": message}
        instance_id = task.payload.get("instance_id")
        if isinstance(instance_id, str) and instance_id:
            result["instance_id"] = instance_id
        return ExecutionResult(status="error", result=result)

    def _run_with_timeout(self, call: Callable[[], ExecutionResult]) -> ExecutionResult:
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
                    task.attempt,
                    status,  # type: ignore[arg-type]
                    result,
                )
                return
            except AgentLabUnavailable as exc:
                if attempt >= self._complete_attempts:
                    raise WorkerFatalError(f"任务 {task.task_id} 提交失败: {exc}") from exc
                delay = self._retry_delay * (2 ** (attempt - 1))
                logger.warning(
                    "任务 %s 提交失败（第 %s 次）: %s",
                    task.task_id,
                    attempt,
                    exc,
                )
                if delay:
                    time.sleep(delay)
            except AgentLabLeaseLost as exc:
                logger.warning("任务 %s 提交时执行已失效，丢弃结果: %s", task.task_id, exc)
                return
            except AgentLabError as exc:
                raise WorkerFatalError(f"任务 {task.task_id} 提交被拒绝: {exc}") from exc


__all__ = ["TaskTimeout", "WorkerFatalError", "WorkerRuntime"]
