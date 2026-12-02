"""09 按会话隔离的 mode 与 /allow（HTTP 契约 seam）。"""
import time

import pytest
from agents.core.mode import AgentMode
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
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
    return base


def test_mode_and_allow_do_not_leak_between_sessions(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]
    send(client, session, "/mode plan")
    assert session.agent.mode_guard.mode is AgentMode.PLAN

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    b_id = sessions_of(current_state(client))[0]["id"]
    send(client, session, "/allow read .")
    assert str(root / "proj") in {
        item.display_path for item in session.agent.mode_guard.approved_read_roots
    }
    assert session.agent.mode_guard.mode is AgentMode.BUILD

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    assert session.agent.mode_guard.mode is AgentMode.PLAN
    assert not session.agent.mode_guard.approved_read_roots

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": b_id})
    assert session.agent.mode_guard.mode is AgentMode.BUILD
    assert str(root / "proj") in {
        item.display_path for item in session.agent.mode_guard.approved_read_roots
    }


def test_draft_state_carries_into_created_session(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "/mode plan")
    send(client, session, "开始")
    session_id = sessions_of(current_state(client))[0]["id"]

    select(client)
    assert session.agent.mode_guard.mode is AgentMode.BUILD

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": session_id})
    assert session.agent.mode_guard.mode is AgentMode.PLAN


def test_abandoned_draft_state_is_discarded(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "/mode plan")
    assert session.agent.mode_guard.mode is AgentMode.PLAN

    select(client)
    assert session.agent.mode_guard.mode is AgentMode.BUILD
    assert not session.agent.mode_guard.approved_read_roots


def test_restart_starts_from_defaults(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "会话")
    session_id = sessions_of(current_state(client))[0]["id"]
    send(client, session, "/mode plan")
    session.shutdown()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert restarted.agent.mode_guard.mode is AgentMode.BUILD
    assert not restarted.agent.mode_guard.approved_read_roots
