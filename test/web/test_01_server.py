"""01 服务骨架：端口/绑定配置与页面外壳（HTTP 契约 seam）。"""
import socket

import pytest
from fastapi.testclient import TestClient

from agents.web.app import create_app
from agents.web.config import (
    ConfigError,
    PortUnavailable,
    ensure_port_free,
    resolve_port,
    ssh_tunnel_hint,
)
from agents.web.session import BindConfig, WebSession


def test_port_defaults_to_8000():
    assert resolve_port(None, 8000) == 8000


def test_cli_port_beats_config_port():
    assert resolve_port("9123", 7000) == 9123


def test_config_port_used_without_cli_arg():
    assert resolve_port(None, 7000) == 7000


def test_env_port_is_ignored(monkeypatch):
    monkeypatch.setenv("MYCODE_WEB_PORT", "9000")
    assert resolve_port(None, 7000) == 7000


@pytest.mark.parametrize("bad", ["abc", "0", "70000", "80.5", "-1"])
def test_invalid_port_is_rejected(bad):
    with pytest.raises(ConfigError):
        resolve_port(bad, 8000)


def test_port_in_use_is_reported():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        with pytest.raises(PortUnavailable):
            ensure_port_free(port)
    finally:
        sock.close()


def test_ssh_hint_carries_port_and_tunnel_command():
    hint = ssh_tunnel_hint(8000)
    assert "8000" in hint
    assert "ssh -N -L 8000:127.0.0.1:8000" in hint


@pytest.fixture
def session(tmp_path):
    ws_root = tmp_path / "root"
    ws_root.mkdir()
    return WebSession(ws_root, BindConfig(host="127.0.0.1", port=8000))


def test_index_page_is_served(session):
    client = TestClient(create_app(session))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "工作区" in resp.text
    assert "对话" in resp.text


def test_state_reports_bind_and_empty_workspaces(session):
    client = TestClient(create_app(session))
    state = client.get("/api/state").json()
    assert state["startup_dir"] == str(session.startup_dir)
    assert state["workspaces"] == []
    assert state["current"] is None
    assert state["running"] is False
    assert state["host"] == "127.0.0.1"
    assert state["port"] == 8000


def test_vendor_assets_are_served_locally(session):
    client = TestClient(create_app(session))
    for name in (
        "marked.min.js",
        "purify.min.js",
        "highlight.min.js",
        "vs2015.min.css",
    ):
        resp = client.get(f"/static/vendor/{name}")
        assert resp.status_code == 200
        assert resp.content


def test_page_requests_do_not_create_events(session):
    client = TestClient(create_app(session))
    client.get("/")
    client.get("/api/state")
    assert session.event_snapshot()[0] == []
