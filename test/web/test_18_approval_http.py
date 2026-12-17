"""18 审批走真实 WebSession：choice 事件、source、grant 与拒绝路径。"""
import json
import time

import pytest
from fastapi.testclient import TestClient

from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


def make_llm(tool_name, arguments):
    class ToolThenAnswerLLM:
        model = "fake-model"

        def __init__(self, *args, **kwargs):
            self.round = 0

        def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
            if self.round == 0:
                self.round += 1
                yield LLMStreamChunk(
                    type=LLMStreamChunkType.DONE,
                    tool_calls=[ToolCall(
                        id="c1", name=tool_name,
                        arguments=json.dumps(arguments),
                    )],
                )
            else:
                yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
                yield LLMStreamChunk(type=LLMStreamChunkType.DONE)

        def invoke_with_tools(self, *args, **kwargs):
            raise AssertionError("not used")

        def invoke(self, *args, **kwargs):
            raise AssertionError("not used")

    return ToolThenAnswerLLM


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


@pytest.fixture
def outside(tmp_path):
    path = tmp_path / "outside"
    path.mkdir()
    (path / "secret.txt").write_text("secret", encoding="utf-8")
    return path


def start(monkeypatch, root, tool_name, arguments):
    import agents.web.agent_factory as factory
    monkeypatch.setattr(factory, "HelloAgentsLLM", make_llm(tool_name, arguments))
    session = WebSession(root, BindConfig())
    client = TestClient(create_app(session))
    assert client.post("/api/workspaces", json={"path": "proj"}).status_code == 200
    return session, client


def wait_for_choice(session, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for event in session.event_snapshot()[0]:
            if event.get("type") == "choice" and event.get("source") == "approval" and not event.get("done"):
                return event
        time.sleep(0.01)
    raise AssertionError("approval choice not found")


def wait_idle(session, timeout=5.0):
    deadline = time.time() + timeout
    while session.running:
        if time.time() > deadline:
            raise AssertionError("run did not finish")
        time.sleep(0.01)


def tool_messages(session):
    history = session.agent.history_manager.get_history()
    return [m for m in history if m.role == "tool"]


def test_permanent_approval_adds_grant_and_reads_outside(root, outside, monkeypatch):
    session, client = start(
        monkeypatch, root, "Read", {"path": str(outside / "secret.txt")}
    )
    try:
        assert client.post("/api/chat", json={"text": "读外部文件"}).status_code == 202
        choice = wait_for_choice(session)
        question = choice["questions"][0]
        assert question["options"] == ["仅本次", "永久允许", "拒绝"]
        assert question["allow_input"] is False
        assert "永久允许将放行目录" in question["question"]
        assert str(outside.resolve()) in question["question"]

        resp = client.post("/api/choice", json={
            "id": choice["id"], "action": "submit",
            "answers": [{"index": 0, "answer": "永久允许"}],
        })
        assert resp.status_code == 200
        wait_idle(session)

        assert str(outside.resolve()) in session.snapshot()["read_roots"]
        assert "secret" in tool_messages(session)[0].content
        done = next(
            e for e in session.event_snapshot()[0]
            if e.get("type") == "choice" and e.get("done")
        )
        assert done["answers"][0]["answer"] == "永久允许"
    finally:
        session.shutdown()


def test_policy_denied_write_does_not_show_approval_card(root, outside, monkeypatch):
    target = outside / "new.txt"
    session, client = start(
        monkeypatch, root, "Write", {"path": str(target), "content": "x"}
    )
    try:
        assert client.post("/api/mode", json={"mode": "plan"}).status_code == 200
        assert client.post("/api/chat", json={"text": "写外部文件"}).status_code == 202
        wait_idle(session)

        assert not any(
            e.get("type") == "choice" for e in session.event_snapshot()[0]
        )
        assert not target.exists()
        assert "被策略拒绝" in tool_messages(session)[0].content
    finally:
        session.shutdown()
