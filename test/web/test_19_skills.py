"""19 技能命令：命中、注入与页面原文。"""
import time

import pytest
from fastapi.testclient import TestClient

from agents.core.mode import AgentMode, ModeGuard
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


class CapturingAgent:
    """记录本轮 stream_run 文本的替身 agent。"""

    def __init__(self, workspace):
        self.guard = ModeGuard(project_root=str(workspace))
        self.runs = []

    @property
    def mode_guard(self):
        return self.guard

    def finalize_trace(self):
        pass

    def stream_run(self, text):
        self.runs.append(text)
        yield from ()


class AgentBuilder:
    def __init__(self):
        self.built = []

    def __call__(self, workspace, approval_handler):
        agent = CapturingAgent(workspace)
        self.built.append(agent)
        return agent

    @property
    def last(self):
        return self.built[-1]


@pytest.fixture
def builder():
    return AgentBuilder()


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


def write_skill(root, dirname, name, description, body):
    skill_dir = root / ".agents" / "skills" / dirname
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return skill_dir


def make_client(root, builder):
    session = WebSession(root, BindConfig(), agent_builder=builder)
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    return client, session


def submit(client, session, text):
    resp = client.post("/api/chat", json={"text": text})
    assert resp.status_code == 202
    deadline = time.time() + 5
    while session.running:
        assert time.time() < deadline, "run 未在超时内结束"
        time.sleep(0.01)
    events, _, _ = session.event_snapshot()
    return events


def command_text(events):
    return "\n".join(
        event.get("text", "")
        for event in events
        if event["type"] in ("command", "error")
    )


def test_skill_command_injects_body_and_request_after_tag(root, builder):
    skill_dir = write_skill(root, "grill", "grill", "访谈", "# 访谈\n\n用 $ARGUMENTS 磨清楚")
    client, session = make_client(root, builder)

    events = submit(client, session, "/grill 看一下登录")

    expected = (
        f'<skill name="grill" dir="{skill_dir}">'
        "# 访谈\n\n用 $ARGUMENTS 磨清楚"
        "</skill>\n\n看一下登录"
    )
    assert builder.last.runs == [expected]
    user_events = [event for event in events if event["type"] == "user"]
    assert user_events[-1]["text"] == "/grill 看一下登录"
    assert session.snapshot()["current_session"]["title"] == "/grill 看一下登录"


def test_skill_command_allows_empty_request(root, builder):
    skill_dir = write_skill(root, "pr", "pr", "写 PR", "# 写 PR\n\n输出正文")
    client, session = make_client(root, builder)

    submit(client, session, "/pr")

    assert builder.last.runs == [
        f'<skill name="pr" dir="{skill_dir}"># 写 PR\n\n输出正文</skill>'
    ]


def test_skill_command_keeps_multiline_request(root, builder):
    skill_dir = write_skill(root, "spec", "spec", "规格", "# 规格\n\n归纳")
    client, session = make_client(root, builder)

    submit(client, session, "/spec 第一行\n第二行")

    assert builder.last.runs == [
        f'<skill name="spec" dir="{skill_dir}"># 规格\n\n归纳</skill>\n\n第一行\n第二行'
    ]


def test_skill_name_is_exact_and_frontmatter_driven(root, builder):
    skill_dir = write_skill(root, "workflow", "triage", "分诊", "# 分诊")
    client, session = make_client(root, builder)

    submit(client, session, "/Grill 错大小写")
    assert builder.last.runs == []
    assert "未知命令" in command_text(session.event_snapshot()[0])

    submit(client, session, "/workflow 目录名不参与")
    assert builder.last.runs == []
    assert "未知命令" in command_text(session.event_snapshot()[0])

    submit(client, session, "/triage 正确")
    assert builder.last.runs == [
        f'<skill name="triage" dir="{skill_dir}"># 分诊</skill>\n\n正确'
    ]


def test_skill_like_with_extra_slash_is_not_injected(root, builder):
    write_skill(root, "grill", "grill", "访谈", "# 访谈")
    client, session = make_client(root, builder)

    submit(client, session, "/grill/extra 文本")

    assert builder.last.runs == ["/grill/extra 文本"]


def test_unknown_command_still_does_not_create_session(root, builder):
    write_skill(root, "grill", "grill", "访谈", "# 访谈")
    client, session = make_client(root, builder)

    submit(client, session, "/nope 请求")

    assert builder.last.runs == []
    assert "未知命令" in command_text(session.event_snapshot()[0])
    assert session.snapshot()["current_session"] is None
    assert session.snapshot()["draft"] is True


@pytest.mark.parametrize("mode", ["plan", "build", "trusted"])
def test_skill_command_works_in_every_mode(root, builder, mode):
    skill_dir = write_skill(root, "review", "review", "评审", "# 评审")
    client, session = make_client(root, builder)

    resp = client.post("/api/mode", json={"mode": mode})
    assert resp.status_code == 200

    submit(client, session, "/review 审一下")

    assert builder.last.runs == [
        f'<skill name="review" dir="{skill_dir}"># 评审</skill>\n\n审一下'
    ]
    assert builder.last.guard.mode is AgentMode(mode)
