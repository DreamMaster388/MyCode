"""FastAPI 应用：页面、状态接口、目录树、工作区、对话与输出流。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .session import (
    AgentBuildError,
    BusyError,
    ChoiceError,
    StorageError,
    WebSession,
    WorkspaceError,
)
from .tree import TreeError, list_directories

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_INDEX = _STATIC_DIR / "index.html"
_POLL_SECONDS = 0.05


class WorkspaceIn(BaseModel):
    path: str


class SessionIn(BaseModel):
    workspace: str
    session_id: str


class SessionRenameIn(BaseModel):
    workspace: str
    session_id: str
    title: str


class ChatIn(BaseModel):
    text: str


class ModeIn(BaseModel):
    mode: str


class PermissionIn(BaseModel):
    kind: str
    path: str


class ChoiceIn(BaseModel):
    id: str
    action: str
    answers: list[Any] | None = None


def create_app(session: WebSession) -> FastAPI:
    app = FastAPI(title="MyCode Web", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.session = session
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(_INDEX, media_type="text/html; charset=utf-8")

    @app.get("/api/state")
    def state() -> dict:
        return session.snapshot()

    @app.post("/api/mode")
    def set_mode(payload: ModeIn) -> dict:
        return _translate(lambda: session.set_mode(payload.mode))

    @app.post("/api/permissions")
    def add_permission(payload: PermissionIn) -> dict:
        return _translate(
            lambda: session.add_permission(payload.kind, payload.path)
        )

    @app.delete("/api/permissions")
    def remove_permission(kind: str, path: str) -> dict:
        return _translate(lambda: session.remove_permission(kind, path))

    @app.get("/api/tree")
    def tree(path: str | None = None) -> dict:
        return _translate(lambda: list_directories(path, session.startup_dir))

    @app.post("/api/workspaces")
    def add_workspace(payload: WorkspaceIn) -> dict:
        return _translate(lambda: session.add_workspace(payload.path))

    @app.delete("/api/workspaces")
    def remove_workspace(path: str) -> dict:
        return _translate(lambda: session.remove_workspace(path))

    @app.post("/api/sessions/open")
    def open_session(payload: SessionIn) -> dict:
        return _translate(lambda: session.open_session(payload.workspace, payload.session_id))

    @app.patch("/api/sessions")
    def rename_session(payload: SessionRenameIn) -> dict:
        return _translate(
            lambda: session.rename_session(
                payload.workspace, payload.session_id, payload.title
            )
        )

    @app.delete("/api/sessions")
    def delete_session(workspace: str, session_id: str) -> dict:
        return _translate(lambda: session.delete_session(workspace, session_id))

    @app.post("/api/chat", status_code=202)
    def chat(payload: ChatIn) -> dict:
        _translate(lambda: session.submit(payload.text))
        return {"ok": True}

    @app.post("/api/choice")
    def answer_choice(payload: ChoiceIn) -> dict:
        return _translate(
            lambda: session.answer_choice(payload.id, payload.action, payload.answers)
        )

    @app.get("/api/stream")
    def stream() -> StreamingResponse:
        return StreamingResponse(
            _event_stream(session),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def _translate(action):
    """把会话层的业务异常映射成 HTTP 状态码。"""
    try:
        return action()
    except (WorkspaceError, TreeError, ChoiceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (AgentBuildError, StorageError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _snapshot_payload(session: WebSession) -> tuple[dict, int, int]:
    events, event_seq, event_epoch = session.event_snapshot()
    state = session.snapshot()
    return (
        {"state": state, "events": events, "event_cursor": event_seq},
        event_epoch,
        state["state_version"],
    )


async def _event_stream(session: WebSession):
    """先回放事件快照，再推增量；断开由浏览器 EventSource 自行重连。

    快照与游标来自同一临界区，避免两次读取之间产生的事件永久丢失。
    """
    payload, event_epoch, version = _snapshot_payload(session)
    yield _sse("snapshot", payload)
    while True:
        await asyncio.sleep(_POLL_SECONDS)

        patches, new_seq, new_epoch = session.event_patches(
            payload["event_cursor"], event_epoch
        )
        if new_epoch != event_epoch:
            payload, event_epoch, version = _snapshot_payload(session)
            yield _sse("snapshot", payload)
            continue
        if patches:
            payload["event_cursor"] = new_seq
            for patch in patches:
                yield _sse("patch", patch)

        if session.state_version != version:
            version = session.state_version
            yield _sse("state", {"state": session.snapshot()})
