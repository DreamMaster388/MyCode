"""06 工作区会话：草稿、首条消息转正、切换与续聊（HTTP 契约 seam）。"""
import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agents.context.history import HistoryManager
from agents.core.message import Message
from agents.core.mode import ModeGuard
from agents.core.streaming import StreamEvent, StreamEventType
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


class RecordingAgent:
    """记录历史与输出；可选 gate 让 run 停在半途。"""

    def __init__(self, workspace, approval_handler, gate=None):
        self.workspace = workspace
        self.history_manager = HistoryManager()
        self.guard = ModeGuard(project_root=str(workspace))
        self.gate = gate
        self.runs = []
        self.finalize_calls = 0

    def finalize_trace(self):
        self.finalize_calls += 1

    @property
    def mode_guard(self):
        return self.guard

    def stream_run(self, text, **kwargs):
        self.runs.append(text)
        reply = f"回答：{text}"
        print(reply)
        self.history_manager.append(Message(text, "user"))
        self.history_manager.append(Message(reply, "assistant"))
        if self.gate is not None:
            self.gate.wait(timeout=5)
        yield StreamEvent.create(
            StreamEventType.LLM_CHUNK, "Fake", text=reply, step=1,
        )
        yield StreamEvent.create(
            StreamEventType.AGENT_FINISH, "Fake", status="success",
            final_text=reply, step=1,
        )


class Builder:
    def __init__(self, gate=None):
        self.gate = gate
        self.built = []

    def __call__(self, workspace, approval_handler):
        agent = RecordingAgent(workspace, approval_handler, self.gate)
        self.built.append(agent)
        return agent


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "other").mkdir()
    return base


@pytest.fixture
def builder():
    return Builder()


@pytest.fixture
def session(root, builder):
    return WebSession(root, BindConfig(), agent_builder=builder)


def make_client(session):
    return TestClient(create_app(session))


def wait_idle(session, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if session.running is False:
            return
        time.sleep(0.01)
    raise AssertionError("run 未在超时内结束")


def select(client, path="proj"):
    return client.post("/api/workspaces", json={"path": path})


def send(client, session, text):
    resp = client.post("/api/chat", json={"text": text})
    assert resp.status_code == 202
    wait_idle(session)


def current_state(client):
    return client.get("/api/state").json()


def sessions_of(state):
    return state["sessions"][state["current_path"]]


def test_select_workspace_starts_empty_draft(session):
    client = make_client(session)
    state = select(client).json()

    assert state["current"] == "proj"
    assert sessions_of(state) == []
    assert state["current_session"] is None
    assert state["draft"] is True
    assert session.event_snapshot()[0] == []


def test_first_chat_creates_session_with_title_and_events(session):
    client = make_client(session)
    select(client)
    send(client, session, "修复登录问题")

    state = current_state(client)
    items = sessions_of(state)
    assert [item["title"] for item in items] == ["修复登录问题"]
    assert state["current_session"]["id"] == items[0]["id"]
    assert state["draft"] is False
    events = session.event_snapshot()[0]
    assert any(event["type"] == "user" and event["text"] == "修复登录问题"
               for event in events)
    assert any(event["type"] == "assistant" and event["text"] == "回答：修复登录问题"
               for event in events)


def test_long_title_is_truncated_and_whitespace_collapsed(session):
    client = make_client(session)
    select(client)
    send(client, session, "  " + "长" * 40 + "\n\n尾巴  ")

    title = sessions_of(current_state(client))[0]["title"]
    assert title == "长" * 30 + "…"


def _event_text(session, event_type):
    return "\n".join(
        event.get("text", "")
        for event in session.event_snapshot()[0]
        if event["type"] == event_type
    )


def test_command_does_not_create_session_and_merges_into_first_chat(session):
    client = make_client(session)
    select(client)
    send(client, session, "/mode 乱写")

    assert sessions_of(current_state(client)) == []
    assert "未知的参数" in _event_text(session, "command")

    send(client, session, "开始")
    state = current_state(client)
    assert len(sessions_of(state)) == 1
    assert "未知的参数" in _event_text(session, "command")
    assert any(
        event["type"] == "user" and event["text"] == "开始"
        for event in session.event_snapshot()[0]
    )


def test_open_session_restores_history_events_and_continues(session, builder):
    client = make_client(session)
    select(client)
    send(client, session, "第一轮")
    session_id = sessions_of(current_state(client))[0]["id"]

    select(client)  # 回到草稿
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    opened_agent = builder.built[-1]
    roles = [message.role for message in opened_agent.history_manager.get_history()]
    assert roles == ["user", "assistant"]
    assert opened_agent.history_manager.get_history()[0].content == "第一轮"
    events = session.event_snapshot()[0]
    assert any(event["type"] == "assistant" and event["text"] == "回答：第一轮"
               for event in events)

    send(client, session, "第二轮")
    history = builder.built[-1].history_manager.get_history()
    assert [message.content for message in history[-2:]] == ["第二轮", "回答：第二轮"]
    assert len(history) == 4
    events = session.event_snapshot()[0]
    assert any(event["type"] == "user" and event["text"] == "第二轮"
               for event in events)


def test_open_session_switches_workspace(session):
    client = make_client(session)
    select(client, "proj")
    send(client, session, "留在 proj")
    session_id = sessions_of(current_state(client))[0]["id"]

    select(client, "other")
    assert current_state(client)["current"] == "other"

    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    assert resp.json()["current"] == "proj"
    assert resp.json()["current_session"]["id"] == session_id


def test_open_unknown_session_is_rejected(session):
    client = make_client(session)
    select(client)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": "s-missing"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]


def test_sessions_are_sorted_by_recent_activity(session):
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    titles = [item["title"] for item in sessions_of(current_state(client))]
    assert titles == ["B", "A"]

    time.sleep(0.02)
    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    send(client, session, "A2")
    titles = [item["title"] for item in sessions_of(current_state(client))]
    assert titles == ["A", "B"]


def test_running_blocks_open_and_new_draft(root):
    gate = threading.Event()
    session = WebSession(root, BindConfig(), agent_builder=Builder(gate))
    client = make_client(session)
    select(client)

    thread = threading.Thread(
        target=lambda: send(client, session, "慢"),
        daemon=True,
    )
    thread.start()
    deadline = time.time() + 5
    while not session.running:
        assert time.time() < deadline
        time.sleep(0.01)

    state = current_state(client)
    session_id = sessions_of(state)[0]["id"]
    blocked_open = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert blocked_open.status_code == 409
    assert select(client).status_code == 409

    gate.set()
    thread.join(timeout=5)
    wait_idle(session)


def test_opening_session_pushes_new_snapshot(session):
    client = make_client(session)
    select(client)
    send(client, session, "一")
    session_id = sessions_of(current_state(client))[0]["id"]
    select(client)  # 切回空草稿

    async def drive():
        from agents.web.app import _event_stream

        gen = _event_stream(session)
        first = await gen.__anext__()
        session.open_session(str(session.startup_dir / "proj"), session_id)
        frames = []
        try:
            frames.append(await asyncio.wait_for(gen.__anext__(), timeout=1))
        except asyncio.TimeoutError:
            pass
        await gen.aclose()
        return first, frames

    first, frames = asyncio.run(drive())
    assert '"events": []' in first
    assert any("回答：一" in frame for frame in frames)
