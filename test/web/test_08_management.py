"""08 会话管理：改名、删除、工作区删除与运行中保护。"""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
from agents.web.store import SessionCorrupt, SessionStore
from test_06_sessions import (
    Builder,
    current_state,
    make_client,
    select,
    send,
    sessions_of,
)


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "other").mkdir()
    return base


def create_session(root, text="会话"):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, text)
    return session, client, sessions_of(current_state(client))[0]["id"]


def test_rename_persists_and_is_sticky(root):
    session, client, session_id = create_session(root, "原名")

    resp = client.patch(
        "/api/sessions",
        json={"workspace": "proj", "session_id": session_id, "title": "新名字"},
    )
    assert resp.status_code == 200
    assert sessions_of(resp.json())[0]["title"] == "新名字"

    send(client, session, "继续")
    assert sessions_of(current_state(client))[0]["title"] == "新名字"

    session.shutdown()
    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    items = restarted.snapshot()["sessions"][str(root / "proj")]
    assert items[0]["title"] == "新名字"


def test_empty_title_is_rejected(root):
    session, client, session_id = create_session(root, "保留标题")
    resp = client.patch(
        "/api/sessions",
        json={"workspace": "proj", "session_id": session_id, "title": "   "},
    )
    assert resp.status_code == 400
    assert sessions_of(current_state(client))[0]["title"] == "保留标题"


def test_delete_session_removes_disk_and_current_returns_to_draft(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    b_id = sessions_of(current_state(client))[0]["id"]

    resp = client.delete(
        "/api/sessions", params={"workspace": "proj", "session_id": a_id}
    )
    assert resp.status_code == 200
    assert [item["title"] for item in sessions_of(resp.json())] == ["B"]
    with pytest.raises(SessionCorrupt):
        SessionStore(root).load("proj", a_id)

    resp = client.delete(
        "/api/sessions", params={"workspace": "proj", "session_id": b_id}
    )
    assert resp.status_code == 200
    state = resp.json()
    assert sessions_of(state) == []
    assert state["current_session"] is None
    assert state["draft"] is True
    assert session.event_snapshot()[0] == []


def test_corrupt_session_can_be_deleted(root):
    session, client, _ = create_session(root, "正常")
    session.shutdown()

    store = SessionStore(root)
    directory = store.workspace_dir("proj")
    (directory / "broken.json").write_text("{not json", encoding="utf-8")

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    client.post("/api/workspaces", json={"path": "proj"})
    resp = client.delete(
        "/api/sessions", params={"workspace": "proj", "session_id": "broken"}
    )
    assert resp.status_code == 200
    items = restarted.snapshot()["sessions"][str(root / "proj")]
    assert all(item["id"] != "broken" for item in items)
    assert not (directory / "broken.json").exists()


def test_delete_workspace_removes_its_sessions(root):
    session, client, _ = create_session(root, "会一起删")
    store = SessionStore(root)
    directory = store.workspace_dir("proj")
    assert directory.is_dir()

    resp = client.delete("/api/workspaces", params={"path": "proj"})
    assert resp.status_code == 200
    assert resp.json()["workspaces"] == []
    assert not directory.exists()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    assert restarted.snapshot()["workspaces"] == []
    assert "proj" not in store.load_index()


def test_running_blocks_rename_and_delete(root):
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

    session_id = sessions_of(current_state(client))[0]["id"]
    rename = client.patch(
        "/api/sessions",
        json={"workspace": "proj", "session_id": session_id, "title": "改名"},
    )
    assert rename.status_code == 409
    delete = client.delete(
        "/api/sessions", params={"workspace": "proj", "session_id": session_id}
    )
    assert delete.status_code == 409

    gate.set()
    thread.join(timeout=5)


def test_rename_after_restart_keeps_history_and_events(root):
    session, client, session_id = create_session(root, "第一轮")
    session.shutdown()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    resp = client.patch(
        "/api/sessions",
        json={"workspace": "proj", "session_id": session_id, "title": "改名后"},
    )
    assert resp.status_code == 200
    restarted.shutdown()

    third = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(third)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    history = third.agent.history_manager.get_history()
    assert [message.content for message in history] == ["第一轮", "回答：第一轮"]
    events = third.event_snapshot()[0]
    assert any(event["type"] == "assistant" and event["text"] == "回答：第一轮"
               for event in events)
