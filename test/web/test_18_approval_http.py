"""18 审批复用 AskUser 的 HTTP + SSE 契约（Seam B）。"""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
from test_03_chat import live_server, read_until


def make_llm(tool_name, arguments):
    class ToolThenAnswerLLM:
        model = "fake-model"

        def __init__(self, *args, **kwargs):
            self.round = 0

        def stream_invoke_with_tools(self, messages, tools,
                                     tool_choice="auto", **kwargs):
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
                yield LLMStreamChunk(
                    type=LLMStreamChunkType.CONTENT, text="完成"
                )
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


def wrap_factory(monkeypatch, tmp_path, tool_name, arguments):
    import agents.web.agent_factory as factory
    from agents.core.app_config import Config as RealConfig

    monkeypatch.setattr(
        factory, "HelloAgentsLLM", make_llm(tool_name, arguments)
    )
    monkeypatch.setattr(
        factory, "Config",
        lambda **kwargs: RealConfig(
            trace={"enabled": True, "dir": str(tmp_path / "traces")}
        ),
    )
    return factory


def has_pending_approval(events):
    for name, data in events:
        if name == "snapshot":
            for event in data.get("events", []):
                if (
                    event.get("type") == "choice"
                    and event.get("source") == "approval"
                    and not event.get("done")
                ):
                    return True
        if name == "patch":
            event = data.get("event") or {}
            if (
                event.get("type") == "choice"
                and event.get("source") == "approval"
                and not event.get("done")
            ):
                return True
    return False


def flatten(events):
    result = []
    for name, data in events:
        if name == "snapshot":
            result.extend(data.get("events", []))
        elif name == "patch":
            event = data.get("event")
            if isinstance(event, dict):
                result.append(event)
    return result


def find_choice(events, done=None):
    for event in events:
        if event.get("type") != "choice":
            continue
        if done is not None and bool(event.get("done")) != done:
            continue
        return event
    return None


def wait_idle(session, timeout=5.0):
    deadline = time.time() + timeout
    while session.running:
        assert time.time() < deadline, "run 未在超时内结束"
        time.sleep(0.01)


def tool_messages(session):
    history = session.agent.history_manager.get_history()
    return [message for message in history if message.role == "tool"]


def test_once_approval_reads_outside_without_extending_roots(
    root, outside, monkeypatch, tmp_path
):
    wrap_factory(
        monkeypatch, tmp_path, "Read",
        {"path": str(outside / "secret.txt")},
    )
    session = WebSession(root, BindConfig())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "读外部文件"}
            ).status_code == 202
            events = read_until(base, has_pending_approval)
            choice = find_choice(flatten(events), done=False)
            assert choice is not None
            assert choice["source"] == "approval"
            assert len(choice["questions"]) == 1
            approval_question = choice["questions"][0]
            assert approval_question["allow_input"] is False
            assert approval_question["options"] == [
                "仅本次", "永久允许", "拒绝",
            ]
            assert "Read" in approval_question["question"]
            assert "读取" in approval_question["question"]
            assert str(outside / "secret.txt") in approval_question["question"]
            assert "永久允许将放行目录" in approval_question["question"]
            assert str(outside) in approval_question["question"]

            assert http.post("/api/choice", json={
                "id": choice["id"],
                "action": "submit",
                "answers": [{"index": 0, "answer": "仅本次"}],
            }).status_code == 200
            wait_idle(session)

            messages = tool_messages(session)
            assert len(messages) == 1
            assert "secret" in messages[0].content
            assert "永久允许将放行目录" not in messages[0].content
            assert session.snapshot()["read_roots"] == []
            done = find_choice(session.event_snapshot()[0], done=True)
            assert done["answers"][0]["answer"] == "仅本次"
            tool_event = next(
                event for event in session.event_snapshot()[0]
                if event.get("type") == "tool" and event.get("name") == "Read"
            )
            assert "secret" in tool_event["result"]
        finally:
            http.close()
            session.shutdown()


def test_permanent_approval_adds_read_root_and_rejects_input(
    root, outside, monkeypatch, tmp_path
):
    wrap_factory(
        monkeypatch, tmp_path, "Read",
        {"path": str(outside / "secret.txt")},
    )
    session = WebSession(root, BindConfig())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "读外部文件"}
            ).status_code == 202
            events = read_until(base, has_pending_approval)
            choice = find_choice(flatten(events), done=False)
            assert choice is not None

            assert http.post("/api/choice", json={
                "id": choice["id"], "action": "input", "value": "x",
            }).status_code == 400
            assert http.post("/api/choice", json={
                "id": choice["id"],
                "action": "submit",
                "answers": [{"index": 0, "answer": "永久允许"}],
            }).status_code == 200
            wait_idle(session)

            assert str(outside.resolve()) in session.snapshot()["read_roots"]
            assert "secret" in tool_messages(session)[0].content
            assert find_choice(
                session.event_snapshot()[0], done=True
            )["answers"][0]["answer"] == "永久允许"
        finally:
            http.close()
            session.shutdown()


def test_deny_approval_returns_access_denied(
    root, outside, monkeypatch, tmp_path
):
    wrap_factory(
        monkeypatch, tmp_path, "Read",
        {"path": str(outside / "secret.txt")},
    )
    session = WebSession(root, BindConfig())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "读外部文件"}
            ).status_code == 202
            events = read_until(base, has_pending_approval)
            choice = find_choice(flatten(events), done=False)
            assert choice is not None

            assert http.post("/api/choice", json={
                "id": choice["id"], "action": "submit",
                "answers": [{"index": 0, "answer": "拒绝"}],
            }).status_code == 200
            wait_idle(session)

            assert "未获批准" in tool_messages(session)[0].content
            assert session.snapshot()["read_roots"] == []
            assert find_choice(
                session.event_snapshot()[0], done=True
            )["answers"][0]["answer"] == "拒绝"
        finally:
            http.close()
            session.shutdown()


def test_cancel_approval_denies_and_keeps_roots(
    root, outside, monkeypatch, tmp_path
):
    wrap_factory(
        monkeypatch, tmp_path, "Read",
        {"path": str(outside / "secret.txt")},
    )
    session = WebSession(root, BindConfig())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "读外部文件"}
            ).status_code == 202
            events = read_until(base, has_pending_approval)
            choice = find_choice(flatten(events), done=False)
            assert choice is not None

            assert http.post("/api/choice", json={
                "id": choice["id"], "action": "cancel",
            }).status_code == 200
            wait_idle(session)

            assert "未获批准" in tool_messages(session)[0].content
            assert session.snapshot()["read_roots"] == []
            done = find_choice(session.event_snapshot()[0], done=True)
            assert done["cancelled"] is True
            assert done["answers"] == []
        finally:
            http.close()
            session.shutdown()


@pytest.mark.parametrize("mode", ["plan", "trusted"])
def test_policy_denied_write_does_not_show_approval_card(
    root, outside, monkeypatch, tmp_path, mode
):
    target = outside / "new.txt"
    wrap_factory(
        monkeypatch, tmp_path, "Write",
        {"path": str(target), "content": "x"},
    )
    session = WebSession(root, BindConfig())
    client = TestClient(create_app(session))
    try:
        assert client.post(
            "/api/workspaces", json={"path": "proj"}
        ).status_code == 200
        session.set_mode(mode)
        assert client.post(
            "/api/chat", json={"text": "写外部文件"}
        ).status_code == 202
        wait_idle(session)

        assert not any(
            event.get("type") == "choice"
            for event in session.event_snapshot()[0]
        )
        assert "未获批准" in tool_messages(session)[0].content
        assert not target.exists()
        assert session.snapshot()["mode"] == mode
    finally:
        session.shutdown()
