"""13 读权限面板：HTTP + SSE 契约 seam。"""
import threading
import time

import httpx
import pytest

from agents.fs import readable_roots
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


def add(client, kind, path):
    return client.post("/api/permissions", json={"kind": kind, "path": path})


def remove(client, kind, path):
    return client.delete("/api/permissions", params={"kind": kind, "path": path})


def read_roots(client):
    return client.get("/api/state").json()["read_roots"]


def test_state_starts_with_empty_read_roots(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    assert read_roots(client) == []


def test_add_read_permission_updates_state_guard_and_policy(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = root / "other"

    resp = add(client, "read", str(outside))
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == [str(outside)]
    assert {item.display_path for item in session.agent.mode_guard.approved_read_roots} == {
        str(outside)
    }
    assert str(outside) in {
        item.display_path for item in readable_roots(session.agent.mode_guard.sandbox_policy())
    }


def test_relative_read_path_resolves_against_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = add(client, "read", "../other")
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == [str(root / "other")]


def test_absolute_read_path_outside_startup_is_allowed(root, tmp_path):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = tmp_path / "outside"
    outside.mkdir()

    resp = add(client, "read", str(outside))
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == [str(outside)]


def test_read_permission_rejects_workspace_root_and_children(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    child = root / "proj" / "data"
    child.mkdir()

    assert add(client, "read", ".").status_code == 400
    assert add(client, "read", "data").status_code == 400
    assert read_roots(client) == []


def test_read_permission_rejects_missing_path_and_file(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    file_path = root / "other" / "note.txt"
    file_path.write_text("x", encoding="utf-8")

    assert add(client, "read", "does-not-exist").status_code == 400
    assert add(client, "read", str(file_path)).status_code == 400
    assert read_roots(client) == []


def test_duplicate_read_permission_is_a_noop(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")

    assert add(client, "read", outside).status_code == 200
    resp = add(client, "read", outside)
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == [outside]


def test_remove_read_permission_updates_state_and_policy(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    add(client, "read", outside)

    resp = remove(client, "read", outside)
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == []
    assert session.agent.mode_guard.approved_read_roots == set()
    assert outside not in {
        item.display_path for item in readable_roots(session.agent.mode_guard.sandbox_policy())
    }

    assert remove(client, "read", outside).status_code == 200


def test_read_permission_is_isolated_per_session_and_restored(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "A")
    a_id = sessions_of(current_state(client))[0]["id"]
    outside = str(root / "other")
    assert add(client, "read", outside).status_code == 200

    time.sleep(0.02)
    select(client)
    send(client, session, "B")
    b_id = sessions_of(current_state(client))[0]["id"]
    assert read_roots(client) == []

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": a_id})
    assert read_roots(client) == [outside]

    client.post("/api/sessions/open", json={"workspace": "proj", "session_id": b_id})
    assert read_roots(client) == []


def test_draft_read_permission_carries_into_created_session(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert add(client, "read", outside).status_code == 200
    send(client, session, "开始")

    assert read_roots(client) == [outside]
    assert sessions_of(current_state(client))


def test_abandoned_draft_read_permission_is_discarded(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str(root / "other")
    assert add(client, "read", outside).status_code == 200

    select(client)

    assert read_roots(client) == []
    assert session.agent.mode_guard.approved_read_roots == set()
    assert sessions_of(current_state(client)) == []


def test_restart_clears_read_permissions(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "会话")
    session_id = sessions_of(current_state(client))[0]["id"]
    assert add(client, "read", str(root / "other")).status_code == 200
    session.shutdown()

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    assert resp.json()["read_roots"] == []


def test_read_permission_requires_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)

    assert add(client, "read", str(root / "other")).status_code == 409
    assert remove(client, "read", str(root / "other")).status_code == 409


def test_read_permission_is_rejected_while_running(root):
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

    assert add(client, "read", str(root / "other")).status_code == 409
    assert remove(client, "read", str(root / "other")).status_code == 409

    gate.set()
    thread.join(timeout=5)


def test_add_read_permission_emits_state_event(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    outside = str(root / "other")
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post("/api/workspaces", json={"path": "proj"}).status_code == 200

            def trigger():
                return http.post(
                    "/api/permissions",
                    json={"kind": "read", "path": outside},
                )

            events = read_until_after_snapshot(
                base,
                trigger,
                lambda items: any(
                    name == "state"
                    and data["state"].get("read_roots") == [outside]
                    for name, data in items
                ),
            )
            assert any(
                name == "state"
                and data["state"].get("read_roots") == [outside]
                for name, data in events
            )
        finally:
            http.close()
