"""04 输入框命令：/mode、/allow 按未知命令处理。"""
import time

import pytest
from fastapi.testclient import TestClient

from agents.core.mode import AgentMode, ModeGuard
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


class GuardedAgent:
    """带持久 ModeGuard 的替身：用来确认命令不再改状态。"""

    def __init__(self, workspace):
        self.guard = ModeGuard(project_root=str(workspace))
        self.runs = []

    def finalize_trace(self):
        pass

    @property
    def mode_guard(self):
        return self.guard

    def stream_run(self, text):
        self.runs.append(text)
        yield from ()


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    (base / "extra").mkdir()
    return base


class AgentBuilder:
    def __init__(self):
        self.built = []

    def __call__(self, workspace, approval_handler):
        agent = GuardedAgent(workspace)
        self.built.append(agent)
        return agent

    @property
    def last(self):
        return self.built[-1]


@pytest.fixture
def builder():
    return AgentBuilder()


@pytest.fixture
def client(root, builder):
    session = WebSession(root, BindConfig(), agent_builder=builder)
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    return client


def run_command(client, text, session):
    resp = client.post("/api/chat", json={"text": text})
    assert resp.status_code == 202
    deadline = time.time() + 5
    while session.running:
        assert time.time() < deadline
        time.sleep(0.01)
    events, _, _ = session.event_snapshot()
    return "\n".join(
        event.get("text", "")
        for event in events
        if event["type"] in ("command", "error")
    )


def test_mode_command_is_unknown_and_does_not_change_mode(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/mode plan", session)

    assert "未知命令" in output
    assert builder.last.guard.mode is AgentMode.BUILD
    assert builder.last.runs == []


def test_allow_command_is_unknown_and_does_not_change_permissions(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/allow read .", session)

    assert "未知命令" in output
    assert builder.last.guard.approved_read_roots == set()
    assert builder.last.guard.approved_write_roots == set()
    assert builder.last.runs == []


def test_allow_without_arguments_is_unknown(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/allow", session)

    assert "未知命令" in output
    assert builder.last.runs == []


def test_unknown_command_is_reported_without_running(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/nope", session)
    assert "未知命令" in output
    assert builder.last.runs == []


def test_unknown_command_does_not_create_session(root, builder, client):
    session = client.app.state.session
    assert session.snapshot()["current_session"] is None

    run_command(client, "/mode plan", session)

    assert session.snapshot()["current_session"] is None
    assert session.snapshot()["draft"] is True
