"""12 模式切换：HTTP 契约 seam。"""
import threading
import time

import pytest

from agents.core.app_config import Config
from agents.web.session import BindConfig, WebSession
from test_06_sessions import Builder, current_state, make_client, select, send, sessions_of


def mode_of(client):
    return client.get("/api/state").json()["mode"]


def test_mode_switch_updates_state_and_security_state(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    assert mode_of(client) == "build"
    resp = client.post("/api/mode", json={"mode": "plan"})

    assert resp.status_code == 200
    assert resp.json()["mode"] == "plan"
    assert session.security_state.preset == "plan"
    assert mode_of(client) == "plan"


def test_mode_switch_rejects_invalid_value_without_changing_state(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = client.post("/api/mode", json={"mode": "nope"})

    assert resp.status_code == 400
    assert mode_of(client) == "build"


def test_mode_switch_requires_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)

    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 409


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

    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 409
    assert mode_of(client) == "build"

    gate.set()
    thread.join(timeout=5)


def test_mode_is_isolated_per_session(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    assert mode_of(client) == "build"

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    assert mode_of(client) == "plan"
    assert session.security_state.preset == "plan"


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "other").mkdir()
    return base


def test_configured_plan_mode_survives_restart_for_history(root):
    config = Config(trace={"enabled": False}, security={"mode": "plan"})
    session = WebSession(root, BindConfig(), agent_builder=Builder(), config=config)
    client = make_client(session)
    select(client)
    send(client, session, "A")
    session_id = sessions_of(current_state(client))[0]["id"]
    session.shutdown()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder(), config=config)
    client2 = make_client(restarted)
    select(client2)
    resp = client2.post(
        "/api/sessions/open", json={"workspace": "proj", "session_id": session_id}
    )

    assert resp.status_code == 200
    assert resp.json()["mode"] == "plan"
    assert restarted.security_state.preset == "plan"
