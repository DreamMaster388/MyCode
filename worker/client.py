"""AgentLab HTTP 客户端：claim / heartbeat / complete。

只负责 HTTP 与错误映射，不决定重试策略；重试由 worker 主循环负责。
"""

from __future__ import annotations

from typing import Any, Sequence
from urllib.parse import quote

import requests

from .protocol import (
    AgentLabBadRequest,
    AgentLabConflict,
    AgentLabError,
    AgentLabLeaseLost,
    AgentLabNotFound,
    AgentLabUnavailable,
    ClaimRequest,
    CompleteRequest,
    HeartbeatRequest,
    ResultStatus,
    Task,
)

DEFAULT_REQUEST_TIMEOUT = 40.0
DEFAULT_CLAIM_POLL_TIMEOUT = 30.0
# claim 的 HTTP 读超时必须比服务端挂起时间长，否则会把正常长轮询当成超时。
CLAIM_EXTRA_TIMEOUT = 5.0


class AgentLabClient:
    def __init__(
        self,
        base_url: str,
        *,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        claim_poll_timeout: float = DEFAULT_CLAIM_POLL_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.request_timeout = request_timeout
        self.claim_poll_timeout = claim_poll_timeout

    # ------------------------------------------------------------------ API --

    def claim(
        self,
        worker_id: str,
        executors: Sequence[str],
        *,
        poll_timeout: float | None = None,
    ) -> Task | None:
        timeout = max(
            self.request_timeout,
            (poll_timeout if poll_timeout is not None else self.claim_poll_timeout)
            + CLAIM_EXTRA_TIMEOUT,
        )
        response = self._post(
            "/api/tasks/claim",
            ClaimRequest(worker_id, executors).to_dict(),
            timeout=timeout,
        )
        if response.status_code == 204:
            return None
        self._raise_for_status(response)
        try:
            return Task.from_dict(response.json())
        except (KeyError, TypeError, ValueError) as exc:
            raise AgentLabBadRequest(f"claim 响应不可解析: {exc}") from exc

    def heartbeat(self, task_id: str, worker_id: str) -> dict[str, Any]:
        response = self._post(
            f"/api/tasks/{quote(task_id, safe='')}/heartbeat",
            HeartbeatRequest(worker_id).to_dict(),
        )
        self._raise_for_status(response)
        return self._json(response)

    def complete(
        self,
        task_id: str,
        worker_id: str,
        status: ResultStatus,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        response = self._post(
            f"/api/tasks/{quote(task_id, safe='')}/complete",
            CompleteRequest(worker_id, status, result).to_dict(),
        )
        self._raise_for_status(response)
        return self._json(response)

    # ------------------------------------------------------------- internals --

    def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> requests.Response:
        url = f"{self.base_url}{path}"
        try:
            return requests.post(
                url,
                json=payload,
                timeout=timeout if timeout is not None else self.request_timeout,
            )
        except requests.RequestException as exc:
            raise AgentLabUnavailable(f"请求 {url} 失败: {exc}") from exc

    @staticmethod
    def _json(response: requests.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise AgentLabBadRequest(
                f"平台响应不是 JSON（HTTP {response.status_code}）"
            ) from exc
        if not isinstance(data, dict):
            raise AgentLabBadRequest("平台响应必须是 JSON object")
        return data

    def _raise_for_status(self, response: requests.Response) -> None:
        if 200 <= response.status_code < 300:
            return
        detail = self._detail(response)
        status = response.status_code
        if status == 404:
            raise AgentLabNotFound(detail, status_code=status)
        if status == 409:
            raise AgentLabConflict(detail, status_code=status)
        if status == 410:
            raise AgentLabLeaseLost(detail, status_code=status)
        if status >= 500:
            raise AgentLabUnavailable(detail, status_code=status)
        raise AgentLabBadRequest(detail, status_code=status)

    @staticmethod
    def _detail(response: requests.Response) -> str:
        try:
            data = response.json()
            if isinstance(data, dict):
                detail = data.get("detail") or data.get("error")
                if detail:
                    return str(detail)
        except ValueError:
            pass
        text = (response.text or "").strip()
        return text[:500] or f"平台返回 HTTP {response.status_code}"


__all__ = ["AgentLabClient", "AgentLabError"]
