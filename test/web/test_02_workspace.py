"""02 工作区：目录选择、切换与重置（HTTP 契约 seam）。"""
import os

import pytest
from fastapi.testclient import TestClient

from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


class FakeAgent:
    """替代真实 agent：记录构造时的根与 finalize 次数。"""

    def __init__(self, workspace, approval_handler):
        self.workspace = workspace
        self.approval_handler = approval_handler
        self.finalize_calls = 0

    def finalize_trace(self):
        self.finalize_calls += 1

    @property
    def mode_guard(self):
        from agents.core.mode import ModeGuard

        return ModeGuard()


class Builder:
    def __init__(self):
        self.built = []

    def __call__(self, workspace, approval_handler):
        agent = FakeAgent(workspace, approval_handler)
        self.built.append(agent)
        return agent


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    base.mkdir()
    (base / "sub1" / "inner").mkdir(parents=True)
    (base / "sub2").mkdir()
    (base / ".hidden").mkdir()
    (base / "file.txt").write_text("x", encoding="utf-8")
    (base / ".git").mkdir()
    (base / "__pycache__").mkdir()
    (base / "node_modules").mkdir()
    os.symlink(base / "sub2", base / "link-to-sub2")
    return base


@pytest.fixture
def builder():
    return Builder()


@pytest.fixture
def session(root, builder):
    return WebSession(root, BindConfig(), agent_builder=builder)


def make_client(session):
    return TestClient(create_app(session))


def test_tree_lists_only_immediate_subdirectories(session):
    tree = make_client(session).get("/api/tree").json()
    names = [child["name"] for child in tree["children"]]
    assert "sub1" in names and "sub2" in names
    assert "file.txt" not in names
    assert ".git" not in names
    assert "__pycache__" not in names
    assert "node_modules" not in names
    assert "link-to-sub2" not in names
    assert tree["path"] == str(session.startup_dir)


def test_tree_does_not_recurse_on_open(session):
    tree = make_client(session).get("/api/tree").json()
    sub1 = {child["name"]: child for child in tree["children"]}["sub1"]
    assert "children" not in sub1


def test_expanding_a_subdirectory_lists_its_own_level(session):
    client = make_client(session)
    sub1 = session.startup_dir / "sub1"
    level = client.get("/api/tree", params={"path": str(sub1)}).json()
    assert level["path"] == str(sub1)
    assert [child["name"] for child in level["children"]] == ["inner"]


def test_hidden_directories_are_listed_and_marked(session):
    tree = make_client(session).get("/api/tree").json()
    hidden = {child["name"]: child for child in tree["children"]}["  .hidden".strip()]
    assert hidden["hidden"] is True


@pytest.mark.parametrize("target", ["outside", "file", "missing"])
def test_tree_rejects_paths_outside_or_not_directories(root, session, tmp_path, target):
    outside = tmp_path / "outside"
    outside.mkdir()
    payload = {
        "outside": str(outside),
        "file": str(root / "file.txt"),
        "missing": str(root / "nope"),
    }[target]
    resp = make_client(session).get("/api/tree", params={"path": payload})
    assert resp.status_code == 400


def test_select_subdirectory_switches_and_keeps_label(session, builder):
    client = make_client(session)
    resp = client.post("/api/workspaces", json={"path": str(session.startup_dir / "sub1")})
    assert resp.status_code == 200
    state = resp.json()
    assert state["current"] == "sub1"
    assert state["workspaces"] == ["sub1"]
    assert builder.built[-1].workspace.name == "sub1"


def test_relative_path_is_resolved_against_startup_dir(session):
    client = make_client(session)
    resp = client.post("/api/workspaces", json={"path": "sub2"})
    assert resp.status_code == 200
    assert resp.json()["current"] == "sub2"


@pytest.mark.parametrize("target", ["self", "outside", "file", "missing"])
def test_invalid_workspace_paths_are_rejected(root, session, tmp_path, target):
    outside = tmp_path / "outside"
    outside.mkdir()
    payload = {
        "self": str(root),
        "outside": str(outside),
        "file": str(root / "file.txt"),
        "missing": str(root / "nope"),
    }[target]
    resp = make_client(session).post("/api/workspaces", json={"path": payload})
    assert resp.status_code == 400
    assert resp.json()["detail"]
    assert session.workspaces == []


def test_switching_clears_output_and_finalizes_previous_agent(session, builder):
    client = make_client(session)
    client.post("/api/workspaces", json={"path": "sub1"})
    session.buffer.append("旧工作区输出")
    client.post("/api/workspaces", json={"path": "sub2"})

    assert session.buffer.snapshot() == ""
    assert builder.built[0].finalize_calls == 1
    assert builder.built[-1].workspace.name == "sub2"


def test_remove_current_returns_to_unselected(session, builder):
    client = make_client(session)
    client.post("/api/workspaces", json={"path": "sub1"})
    session.buffer.append("有内容")
    resp = client.delete("/api/workspaces", params={"path": "sub1"})
    assert resp.status_code == 200
    state = resp.json()
    assert state["current"] is None
    assert state["workspaces"] == []
    assert session.buffer.snapshot() == ""
    assert builder.built[0].finalize_calls == 1


def test_remove_other_workspace_keeps_current(session):
    client = make_client(session)
    client.post("/api/workspaces", json={"path": "sub1"})
    client.post("/api/workspaces", json={"path": "sub2"})
    resp = client.delete("/api/workspaces", params={"path": "sub1"})
    assert resp.status_code == 200
    assert resp.json()["current"] == "sub2"
    assert resp.json()["workspaces"] == ["sub2"]


def test_remove_unknown_workspace_is_rejected(session):
    resp = make_client(session).delete("/api/workspaces", params={"path": "sub1"})
    assert resp.status_code == 400


def test_workspace_list_is_restored_after_restart(root, builder):
    first = WebSession(root, BindConfig(), agent_builder=builder)
    make_client(first).post("/api/workspaces", json={"path": "sub1"})
    restarted = WebSession(root, BindConfig(), agent_builder=builder)
    state = restarted.snapshot()
    assert state["workspaces"] == ["sub1"]
    assert state["current"] is None
    assert state["current_session"] is None


class ExplodingBuilder:
    def __init__(self):
        self.calls = 0

    def __call__(self, workspace, approval_handler):
        self.calls += 1
        if self.calls > 1:
            raise RuntimeError("模型不可用")
        return FakeAgent(workspace, approval_handler)


def test_build_failure_keeps_previous_state(root):
    builder = ExplodingBuilder()
    session = WebSession(root, BindConfig(), agent_builder=builder)
    client = make_client(session)
    client.post("/api/workspaces", json={"path": "sub1"})

    resp = client.post("/api/workspaces", json={"path": "sub2"})
    assert resp.status_code == 500
    assert "模型不可用" in resp.json()["detail"]

    state = client.get("/api/state").json()
    assert state["workspaces"] == ["sub1"]
    assert state["current"] == "sub1"
    assert session.agent.workspace.name == "sub1"


def test_build_output_does_not_reach_terminal_or_buffer(root):
    import io
    import sys

    def noisy_builder(workspace, approval_handler):
        print("✅ 工具 'Read' 已注册。")
        return FakeAgent(workspace, approval_handler)

    session = WebSession(root, BindConfig(), agent_builder=noisy_builder)
    terminal = io.StringIO()
    original = sys.stdout
    sys.stdout = terminal
    try:
        client = TestClient(create_app(session))
        assert client.post("/api/workspaces", json={"path": "sub1"}).status_code == 200
    finally:
        sys.stdout = original

    assert terminal.getvalue() == ""
    assert "已注册" not in session.output_text()
