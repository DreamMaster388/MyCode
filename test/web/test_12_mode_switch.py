"""12 模式切换：HTTP + SSE 契约 seam。"""
import threading
import time

import httpx
import pytest

from agents.core.mode import AgentMode
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
from test_03_chat import live_server, read_until_after_snapshot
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


def mode_of(client):
    return client.get("/api/state").json()["mode"]


def test_state_reports_build_by_default_and_mode_switch_updates_guard(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    assert mode_of(client) == "build"
    resp = client.post("/api/mode", json={"mode": "plan"})
    assert resp.status_code == 200
    assert resp.json()["mode"] == "plan"
    assert session.agent.mode_guard.mode is AgentMode.PLAN
    assert mode_of(client) == "plan"


def test_mode_switch_rejects_invalid_value_without_changing_state(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = client.post("/api/mode", json={"mode": "nope"})
    assert resp.status_code == 400
    assert mode_of(client) == "build"
    assert session.agent.mode_guard.mode is AgentMode.BUILD


def test_mode_switch_requires_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)

    resp = client.post("/api/mode", json={"mode": "plan"})
    assert resp.status_code == 409


def test_mode_switch_is_rejected_while_running(root):
    gate = threading.Event()
    session = WebSession(root, BindConfig(), agent_builder=Builder(gate))
    client = make_client(session)
    select(client)

    thread = threading.Thread(target=lambda: send(client, session, "慢"), daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not session.running:
        assert time.time() < deadline
        time.sleep(0.01)

    resp = client.post("/api/mode", json={"mode": "plan"})
    assert resp.status_code == 409
    assert mode_of(client) == "build"

    gate.set()
    thread.join(timeout=5)


def test_mode_switch_preserves_existing_roots(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    guard = session.agent.mode_guard
    guard.add_read_root(str(root / "other"))
    guard.add_write_root(str(root / "other"))

    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200
    assert {item.display_path for item in guard.approved_read_roots} == {
        str(root / "other")
    }
    assert {item.display_path for item in guard.approved_write_roots} == {
        str(root / "other")
    }


def test_mode_is_isolated_per_session_and_restored_on_switch(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    b_id = sessions_of(current_state(client))[0]["id"]
    assert mode_of(client) == "build"

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    assert mode_of(client) == "plan"
    assert session.agent.mode_guard.mode is AgentMode.PLAN

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": b_id})
    assert mode_of(client) == "build"
    assert session.agent.mode_guard.mode is AgentMode.BUILD


def test_draft_mode_carries_into_created_session(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200
    send(client, session, "开始")

    assert mode_of(client) == "plan"
    assert session.agent.mode_guard.mode is AgentMode.PLAN
    assert sessions_of(current_state(client))


def test_abandoned_draft_mode_is_discarded(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200

    select(client)

    assert mode_of(client) == "build"
    assert session.agent.mode_guard.mode is AgentMode.BUILD
    assert sessions_of(current_state(client)) == []


def test_restart_starts_from_build(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "会话")
    session_id = sessions_of(current_state(client))[0]["id"]
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200
    session.shutdown()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    assert resp.json()["mode"] == "build"
    assert restarted.agent.mode_guard.mode is AgentMode.BUILD


def test_mode_switch_emits_state_event(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post("/api/workspaces", json={"path": "proj"}).status_code == 200

            def trigger():
                return http.post("/api/mode", json={"mode": "plan"})

            events = read_until_after_snapshot(
                base,
                trigger,
                lambda items: any(
                    name == "state" and data["state"].get("mode") == "plan"
                    for name, data in items
                ),
            )
            assert any(
                name == "state" and data["state"].get("mode") == "plan"
                for name, data in events
            )
        finally:
            http.close()
