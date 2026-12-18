"""mock AgentLab：只实现 claim / heartbeat / complete 三个端点。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel

from .store import MockSettings, MockTaskError, TaskStore


class ClaimBody(BaseModel):
    worker_id: str
    executors: list[str] = []


class HeartbeatBody(BaseModel):
    worker_id: str


class CompleteBody(BaseModel):
    worker_id: str
    status: Literal["ok", "error"]
    result: dict[str, Any]


def create_app(
    settings: MockSettings,
    initial_tasks: Iterable[dict[str, Any]] = (),
) -> FastAPI:
    app = FastAPI(title="mock AgentLab")
    store = TaskStore(settings)
    app.state.settings = settings
    app.state.store = store

    for item in initial_tasks:
        store.submit(
            agent_config_id=str(item["agent_config_id"]),
            executor=str(item["executor"]),
            payload=dict(item.get("payload") or {}),
        )

    @app.post("/api/tasks/claim")
    async def claim(body: ClaimBody) -> Response:
        deadline = time.monotonic() + settings.claim_poll_timeout
        while True:
            task = store.claim(body.worker_id, body.executors)
            if task is not None:
                return Response(
                    content=_json_bytes(task),
                    media_type="application/json",
                    status_code=200,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return Response(status_code=204)
            await asyncio.sleep(min(0.05, remaining))

    @app.post("/api/tasks/{task_id}/heartbeat")
    def heartbeat(task_id: str, body: HeartbeatBody) -> dict[str, Any]:
        try:
            return store.heartbeat(task_id, body.worker_id)
        except MockTaskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/tasks/{task_id}/complete")
    def complete(task_id: str, body: CompleteBody) -> dict[str, Any]:
        try:
            return store.complete(
                task_id,
                body.worker_id,
                body.status,
                body.result,
            )
        except MockTaskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return app


def _json_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


__all__ = ["create_app"]
