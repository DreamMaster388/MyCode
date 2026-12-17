"""13 权限面板：只查看/撤销审批产生的 grant。"""
import pytest

from agents.web.session import BindConfig, WebSession
from test_06_sessions import Builder, make_client, select


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "other").mkdir()
    return base


def test_panel_lists_and_revokes_grants(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    outside = str((root / "other").resolve())
    session.security_state.add_read_grant(outside)
    session.security_state.add_write_grant(outside)

    state = client.get("/api/state").json()
    assert state["read_roots"] == [outside]
    assert state["write_roots"] == [outside]

    assert client.delete(
        "/api/permissions", params={"kind": "read", "path": outside}
    ).status_code == 200
    state = client.get("/api/state").json()
    assert state["read_roots"] == []
    assert state["write_roots"] == [outside]


def test_revoke_unknown_path_is_noop(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = client.delete(
        "/api/permissions", params={"kind": "read", "path": "/nope"}
    )

    assert resp.status_code == 200
    assert resp.json()["read_roots"] == []


def test_invalid_kind_is_rejected(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = client.delete(
        "/api/permissions", params={"kind": "nope", "path": "/tmp"}
    )

    assert resp.status_code == 400


def test_permission_revoke_requires_workspace(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)

    resp = client.delete(
        "/api/permissions", params={"kind": "read", "path": "/tmp"}
    )

    assert resp.status_code == 409


def test_manual_add_endpoint_is_gone(root):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)

    resp = client.post("/api/permissions", json={"kind": "read", "path": "/tmp"})

    assert resp.status_code == 405
