"""任务执行期间的心跳续租线程。"""

from __future__ import annotations

import logging
import threading

from .client import AgentLabClient
from .protocol import (
    AgentLabConflict,
    AgentLabError,
    AgentLabLeaseLost,
    AgentLabNotFound,
)

logger = logging.getLogger("worker.heartbeat")


class Heartbeat:
    """只续租；终态错误时停止，不中断执行器。"""

    def __init__(
        self,
        client: AgentLabClient,
        worker_id: str,
        task_id: str,
        attempt: int,
        *,
        interval: float,
    ) -> None:
        self._client = client
        self._worker_id = worker_id
        self._task_id = task_id
        self._attempt = attempt
        self._interval = interval
        self._stop = threading.Event()
        self.lost = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("heartbeat 已启动")
        self._thread = threading.Thread(
            target=self._loop,
            name=f"heartbeat-{self._task_id[:8]}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._client.heartbeat(self._task_id, self._worker_id, self._attempt)
            except (AgentLabLeaseLost, AgentLabNotFound, AgentLabConflict) as exc:
                logger.warning(
                    "任务 %s 心跳终止（HTTP %s）: %s",
                    self._task_id,
                    exc.status_code,
                    exc,
                )
                self.lost.set()
                return
            except AgentLabError as exc:
                if not exc.retryable:
                    logger.error("任务 %s 心跳失败: %s", self._task_id, exc)
                    self.lost.set()
                    return
                logger.warning("任务 %s 心跳暂不可用: %s", self._task_id, exc)
            except Exception:  # noqa: BLE001 - 心跳线程不能拖垮任务
                logger.exception("任务 %s 心跳异常", self._task_id)
            if self._stop.wait(self._interval):
                return


__all__ = ["Heartbeat"]
