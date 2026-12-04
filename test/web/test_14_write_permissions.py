"""14 写权限与模式联动：HTTP 契约 seam。"""
import threading
import time

import httpx
import pytest

from agents.fs import writable_roots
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
from test_13_permissions import add, remove


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "other").mkdir()
    (base / "extra").mkdir()
    return base


def write_roots(client):
    return client.get("/api/state").json()["write_roots"]


def test_write_permission_updates_state_guard_and_policy(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")

    resp = add(client, "write", outside)
    assert resp.status_code == 200
    assert resp.json()["write_roots"] == [outside]
    assert {item.display_path for item in session.agent.mode_guard.approved_write_roots} == {
        outside
    }
    assert outside in {
        item.display_path for item in writable_roots(session.agent.mode_guard.sandbox_policy())
    }


def test_read_and_write_permissions_are_independent(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")

    assert add(client, "read", outside).status_code == 200
    assert add(client, "write", outside).status_code == 200
    state = client.get("/api/state").json()
    assert state["read_roots"] == [outside]
    assert state["write_roots"] == [outside]

    assert remove(client, "read", outside).status_code == 200
    state = client.get("/api/state").json()
    assert state["read_roots"] == []
    assert state["write_roots"] == [outside]
    assert session.agent.mode_guard.approved_read_roots == set()
    assert {item.display_path for item in session.agent.mode_guard.approved_write_roots} == {
        outside
    }


def test_write_only_permission_does_not_grant_read(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")

    assert add(client, "write", outside).status_code == 200
    assert client.get("/api/state").json()["read_roots"] == []


def test_draft_write_permission_carries_into_created_session(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert add(client, "write", outside).status_code == 200
    send(client, session, "开始")

    assert write_roots(client) == [outside]
    assert sessions_of(current_state(client))


def test_abandoned_draft_write_permission_is_discarded(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert add(client, "write", outside).status_code == 200

    select(client)

    assert write_roots(client) == []
    assert session.agent.mode_guard.approved_write_roots == set()
    assert sessions_of(current_state(client)) == []


def test_plan_rejects_write_add_but_keeps_and_allows_removing_existing(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert add(client, "write", outside).status_code == 200
    assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200

    assert write_roots(client) == [outside]
    assert writable_roots(session.agent.mode_guard.sandbox_policy()) == []
    assert add(client, "write", str(root / "extra")).status_code == 400
    assert remove(client, "write", outside).status_code == 200
    assert write_roots(client) == []


def test_trusted_reads_all_and_keeps_write_permission_effective(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert client.post("/api/mode", json={"mode": "trusted"}).status_code == 200

    assert add(client, "read", outside).status_code == 200
    assert add(client, "write", outside).status_code == 200
    state = client.get("/api/state").json()
    assert state["read_roots"] == [outside]
    assert state["write_roots"] == [outside]
    policy = session.agent.mode_guard.sandbox_policy()
    assert policy.read_all is True
    assert outside in {item.display_path for item in writable_roots(policy)}


def test_write_permission_rejects_workspace_root_and_child(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    child = root / "proj" / "data"
    child.mkdir()

    assert add(client, "write", ".").status_code == 400
    assert add(client, "write", "data").status_code == 400
    assert write_roots(client) == []


def test_write_permission_rejects_missing_path_and_file(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    file_path = root / "other" / "note.txt"
    file_path.write_text("x", encoding="utf-8")

    assert add(client, "write", "does-not-exist").status_code == 400
    assert add(client, "write", str(file_path)).status_code == 400
    assert write_roots(client) == []


def test_write_permission_is_isolated_per_session_and_cleared_on_restart(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]
    outside = str(root / "other")
    assert add(client, "write", outside).status_code == 200

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    b_id = sessions_of(current_state(client))[0]["id"]
    assert write_roots(client) == []

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    assert write_roots(client) == [outside]

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": b_id})
    assert write_roots(client) == []

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    session.shutdown()
    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": a_id},
    )
    assert resp.status_code == 200
    assert resp.json()["write_roots"] == []


def test_write_permission_requires_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)

    assert add(client, "write", str(root / "other")).status_code == 409
    assert remove(client, "write", str(root / "other")).status_code == 409


def test_write_permission_is_rejected_while_running(root):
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

    assert add(client, "write", str(root / "other")).status_code == 409
    assert remove(client, "write", str(root / "other")).status_code == 409

    gate.set()
    thread.join(timeout=5)


def test_add_write_permission_emits_state_event(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    outside = str(root / "other")
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post("/api/workspaces", json={"path": "proj"}).status_code == 200

            def trigger():
                return httpx.post(
                    f"{base}/api/permissions",
                    json={"kind": "write", "path": outside},
                    timeout=5,
                )

            events = read_until_after_snapshot(
                base,
                trigger,
                lambda items: any(
                    name == "state"
                    and data["state"].get("write_roots") == [outside]
                    for name, data in items
                ),
            )
            assert any(
                name == "state"
                and data["state"].get("write_roots") == [outside]
                for name, data in events
            )
        finally:
            http.close()
