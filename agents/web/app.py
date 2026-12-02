"""FastAPI 应用：页面、状态接口、目录树、工作区、对话与输出流。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from .session import AgentBuildError, BusyError, StorageError, WebSession, WorkspaceError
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


def create_app(session: WebSession) -> FastAPI:
    app = FastAPI(title="MyCode Web", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.session = session

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(_INDEX, media_type="text/html; charset=utf-8")

    @app.get("/api/state")
    def state() -> dict:
        return session.snapshot()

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
    except (WorkspaceError, TreeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (AgentBuildError, StorageError) as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _event_stream(session: WebSession):
    """先回放当前输出快照，再推增量；断开由浏览器 EventSource 自行重连。

    快照文本与增量游标必须在同一临界区取回，否则两次读取之间写入的输出会永久丢失。
    """
    text, seq, epoch = session.buffer.snapshot_with_cursor()
    state = session.snapshot()
    yield _sse("snapshot", {"state": state, "buffer": text})
    version = state["state_version"]
    while True:
        await asyncio.sleep(_POLL_SECONDS)
        text, new_seq, new_epoch = session.buffer.since(seq, epoch)
        if new_epoch != epoch:
            epoch, seq = new_epoch, new_seq
            state = session.snapshot()
            version = state["state_version"]
            yield _sse("snapshot", {"state": state, "buffer": text})
            continue
        if text:
            seq = new_seq
            yield _sse("text", {"text": text})
        if session.state_version != version:
            version = session.state_version
            yield _sse("state", {"state": session.snapshot()})
