"""04 输入框内的 /mode、/allow（HTTP 契约 seam）。"""
import time

import pytest
from fastapi.testclient import TestClient

from agents.core.mode import AgentMode, ModeGuard
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


class GuardedAgent:
    """带持久 ModeGuard 的替身：命令会改它，run 会记录调用。"""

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


def test_mode_command_switches_guard_mode(root, builder, client):
    session = client.app.state.session
    run_command(client, "/mode plan", session)
    assert builder.last.guard.mode is AgentMode.PLAN
    assert builder.last.runs == []


def test_mode_success_reports_confirmation(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/mode plan", session)
    assert "plan" in output
    assert builder.last.runs == []


def test_invalid_mode_prints_usage_without_running(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/mode 乱写", session)
    assert "未知的参数" in output
    assert builder.last.runs == []


def test_allow_list_is_shown_in_output(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/allow", session)
    assert "批准目录" in output
    assert builder.last.runs == []


def test_allow_read_adds_approved_root_rooted_at_workspace(root, builder, client):
    session = client.app.state.session
    workspace = session.current
    output = run_command(client, "/allow read .", session)
    assert "已批准" in output
    assert builder.last.guard.approved_read_roots
    assert str(workspace) in {root_.display_path for root_ in builder.last.guard.approved_read_roots}


def test_allow_rejects_missing_directory(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/allow read does-not-exist", session)
    assert "目录不存在或不是目录" in output
    assert builder.last.runs == []


def test_unknown_command_is_reported_without_running(root, builder, client):
    session = client.app.state.session
    output = run_command(client, "/nope", session)
    assert "未知命令" in output
    assert builder.last.runs == []
