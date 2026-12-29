"""mock AgentLab：只实现 claim / heartbeat / complete 三个端点。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from .store import MockSettings, MockTaskError, TaskStore

ExecutorName = Literal["swebench_generate", "swebench_judge"]


class _WorkerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worker_id: str = Field(min_length=1, max_length=128)

    @field_validator("worker_id")
    @classmethod
    def _worker_id_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("worker_id 不能为空")
        return value


class ClaimBody(_WorkerBody):
    executors: list[ExecutorName] = Field(min_length=1)
    wait_seconds: float = Field(30.0, ge=0, le=60)

    @field_validator("executors")
    @classmethod
    def _executors_are_unique(cls, value: list[ExecutorName]) -> list[ExecutorName]:
        if len(value) != len(set(value)):
            raise ValueError("executors 不能重复")
        return value


class HeartbeatBody(_WorkerBody):
    attempt: StrictInt = Field(ge=1)


class CompleteBody(_WorkerBody):
    attempt: StrictInt = Field(ge=1)
    status: Literal["ok", "error"]
    result: dict[str, Any]


def create_app(
    settings: MockSettings,
    initial_tasks: Iterable[dict[str, Any]] = (),
    initial_agent_configs: dict[str, dict[str, Any]] | None = None,
) -> FastAPI:
    app = FastAPI(title="mock AgentLab")
    store = TaskStore(settings)
    app.state.settings = settings
    app.state.store = store

    for config_id, config in (initial_agent_configs or {}).items():
        store.register_agent_config(config_id, config)

    @app.exception_handler(RequestValidationError)
    async def _request_validation_error(_request, exc: RequestValidationError) -> JSONResponse:
        messages = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", ()))
            message = str(error.get("msg", "参数不合法"))
            messages.append(f"{location}: {message}" if location else message)
        return JSONResponse(
            status_code=400,
            content={"detail": "；".join(messages) or "请求体不合法"},
        )

    for item in initial_tasks:
        config_id = item["agent_config_id"]
        store.submit(
            agent_config_id=None if config_id is None else str(config_id),
            executor=str(item["executor"]),
            payload=dict(item.get("payload") or {}),
        )

    @app.post("/api/tasks/claim")
    async def claim(body: ClaimBody) -> Response:
        deadline = time.monotonic() + max(0.0, body.wait_seconds)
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
            return store.heartbeat(task_id, body.worker_id, body.attempt)
        except MockTaskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.post("/api/tasks/{task_id}/complete")
    def complete(task_id: str, body: CompleteBody) -> dict[str, Any]:
        try:
            return store.complete(
                task_id,
                body.worker_id,
                body.attempt,
                body.status,
                body.result,
            )
        except MockTaskError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/agent-configs/{agent_config_id}")
    def agent_config(agent_config_id: str) -> dict[str, Any]:
        config = store.get_agent_config(agent_config_id)
        if config is None:
            raise HTTPException(status_code=404, detail="agent 配置不存在")
        return {"agent_config_id": agent_config_id, "config": config}

    return app


def _json_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


__all__ = ["create_app"]
