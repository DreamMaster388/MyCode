"""16 选择请求的 HTTP + SSE 契约（Seam B）。"""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from agents.core.mode import ModeGuard
from agents.core.streaming import StreamEvent, StreamEventType
from agents.web.app import create_app
from agents.web.ask_user_tool import CANCEL_TEXT
from agents.web.session import BindConfig, WebSession
from agents.web.store import SessionStore
from test_03_chat import live_server, read_until


class ScriptedAskAgent:
    """按脚本调用 AskUser 的替身 agent。"""

    def __init__(self, tool, args, times=1):
        self.tool = tool
        self.args = dict(args)
        self.times = times
        self.results = []

    @property
    def mode_guard(self):
        return ModeGuard()

    def finalize_trace(self):
        pass

    def stream_run(self, text):
        for index in range(self.times):
            yield StreamEvent.create(
                StreamEventType.TOOL_CALL_START, "CodingAgent", step=1,
                tool_call_id=f"c{index}", tool_name="AskUser",
                args=dict(self.args),
            )
            response = self.tool.run(dict(self.args))
            self.results.append(response.text)
            yield StreamEvent.create(
                StreamEventType.TOOL_CALL_FINISH, "CodingAgent", step=1,
                tool_call_id=f"c{index}", tool_name="AskUser",
                result=response.text,
            )
        yield StreamEvent.create(
            StreamEventType.AGENT_FINISH, "CodingAgent",
            status="success", final_text="done", step=1,
        )


def make_session(root, args, times=1):
    return WebSession(
        root, BindConfig(),
        agent_builder=lambda ws, handler: ScriptedAskAgent(
            handler.ask_tool, args, times
        ),
    )


def make_client(session):
    return TestClient(create_app(session))


def select(client):
    assert client.post(
        "/api/workspaces", json={"path": "proj"}
    ).status_code == 200


def submit(client, text="问"):
    assert client.post("/api/chat", json={"text": text}).status_code == 202


def pending_choice(session):
    for event in session.event_snapshot()[0]:
        if event.get("type") == "choice" and not event.get("done"):
            return event
    return None


def wait_for_choice(session, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        event = pending_choice(session)
        if event is not None:
            return event
        time.sleep(0.01)
    raise AssertionError("没有等到待答选择")


def wait_idle(session, timeout=5.0):
    deadline = time.time() + timeout
    while session.running:
        assert time.time() < deadline, "run 未在超时内结束"
        time.sleep(0.01)


def find_choice(events, done=None):
    for event in events:
        if event.get("type") != "choice":
            continue
        if done is not None and bool(event.get("done")) != done:
            continue
        return event
    return None


def has_pending_choice(stream_events):
    for name, data in stream_events:
        if name == "snapshot":
            if find_choice(data.get("events", []), done=False) is not None:
                return True
        if name == "patch":
            event = data.get("event")
            if isinstance(event, dict) and event.get("type") == "choice" \
                    and not event.get("done"):
                return True
    return False


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


def options_args(allow_input=False):
    return {
        "question": "选哪个？",
        "options": ["A", "B"],
        "allow_input": allow_input,
    }


def test_pending_choice_reaches_sse_and_answer_updates_event(root):
    session = make_session(root, options_args())
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "问"}
            ).status_code == 202

            events = read_until(base, has_pending_choice)
            choice = find_choice(_flatten(events), done=False)
            assert choice is not None
            assert choice["source"] == "model"
            assert choice["question"] == "选哪个？"
            assert choice["options"] == ["A", "B"]
            assert choice["allow_input"] is False
            assert choice["step"] == 1

            # 模拟刷新：新 SSE 连接的快照里仍有待答卡片。
            refreshed = read_until(base, has_pending_choice)
            refreshed_choice = find_choice(_flatten(refreshed), done=False)
            assert refreshed_choice is not None
            assert refreshed_choice["id"] == choice["id"]

            resp = http.post(
                "/api/choice",
                json={"id": choice["id"], "action": "select", "value": "B"},
            )
            assert resp.status_code == 200
            wait_idle(session)

            answer = find_choice(session.event_snapshot()[0], done=True)
            assert answer["answer"] == "B"
            assert session.agent is not None
            assert session._current_session is not None
            assert "AskUser" not in [
                event.get("name") for event in session.event_snapshot()[0]
                if event.get("type") == "tool"
            ]
        finally:
            http.close()


def _flatten(stream_events):
    events = []
    for name, data in stream_events:
        if name == "snapshot":
            events.extend(data.get("events", []))
        elif name == "patch":
            event = data.get("event")
            if isinstance(event, dict):
                events.append(event)
    return events


def test_answer_validation_keeps_choice_pending(root):
    session = make_session(root, options_args())
    client = make_client(session)
    select(client)
    submit(client)
    choice = wait_for_choice(session)
    cid = choice["id"]

    assert client.post("/api/choice", json={
        "id": cid, "action": "select", "value": "Z",
    }).status_code == 400
    assert client.post("/api/choice", json={
        "id": cid, "action": "input", "value": "x",
    }).status_code == 400
    assert client.post("/api/choice", json={
        "id": cid, "action": "bogus",
    }).status_code == 400
    assert pending_choice(session) is not None

    assert client.post("/api/choice", json={
        "id": cid, "action": "select", "value": "A",
    }).status_code == 200
    wait_idle(session)
    assert find_choice(session.event_snapshot()[0])["answer"] == "A"


def test_cancel_returns_fixed_string(root):
    session = make_session(root, options_args())
    client = make_client(session)
    select(client)
    submit(client)
    choice = wait_for_choice(session)

    assert client.post("/api/choice", json={
        "id": choice["id"], "action": "cancel",
    }).status_code == 200
    wait_idle(session)

    assert find_choice(session.event_snapshot()[0])["answer"] == CANCEL_TEXT
    assert session.agent.results == [CANCEL_TEXT]


def test_free_input_is_trimmed_and_empty_rejected(root):
    session = make_session(root, options_args(allow_input=True))
    client = make_client(session)
    select(client)
    submit(client)
    choice = wait_for_choice(session)
    cid = choice["id"]

    assert client.post("/api/choice", json={
        "id": cid, "action": "input", "value": "   ",
    }).status_code == 400
    assert pending_choice(session) is not None

    assert client.post("/api/choice", json={
        "id": cid, "action": "input", "value": "  hello  ",
    }).status_code == 200
    wait_idle(session)
    assert find_choice(session.event_snapshot()[0])["answer"] == "hello"
    assert session.agent.results == ["hello"]


def test_unknown_and_finished_choice_return_409(root):
    session = make_session(root, options_args())
    client = make_client(session)
    select(client)
    assert client.post("/api/choice", json={
        "id": "e999", "action": "cancel",
    }).status_code == 409

    submit(client)
    choice = wait_for_choice(session)
    assert client.post("/api/choice", json={
        "id": choice["id"], "action": "select", "value": "A",
    }).status_code == 200
    wait_idle(session)
    assert client.post("/api/choice", json={
        "id": choice["id"], "action": "select", "value": "B",
    }).status_code == 409


def test_sequential_choices_wait_for_each_turn(root):
    session = make_session(root, options_args(), times=2)
    client = make_client(session)
    select(client)
    submit(client)

    first = wait_for_choice(session)
    assert client.post("/api/choice", json={
        "id": first["id"], "action": "select", "value": "A",
    }).status_code == 200

    deadline = time.time() + 5
    second = None
    while time.time() < deadline:
        second = pending_choice(session)
        if second is not None and second["id"] != first["id"]:
            break
        time.sleep(0.01)
    assert second is not None and second["id"] != first["id"]

    assert client.post("/api/choice", json={
        "id": second["id"], "action": "select", "value": "B",
    }).status_code == 200
    wait_idle(session)

    choices = [
        event for event in session.event_snapshot()[0]
        if event.get("type") == "choice"
    ]
    assert [event["answer"] for event in choices] == ["A", "B"]
    assert session.agent.results == ["A", "B"]


def test_answered_choice_persists_with_session(root):
    session = make_session(root, options_args())
    client = make_client(session)
    select(client)
    submit(client)
    choice = wait_for_choice(session)
    assert client.post("/api/choice", json={
        "id": choice["id"], "action": "select", "value": "B",
    }).status_code == 200
    wait_idle(session)

    state = client.get("/api/state").json()
    sid = state["current_session"]["id"]
    saved = SessionStore(root).load("proj", sid)
    saved_choice = find_choice(saved["events"], done=True)
    assert saved_choice is not None
    assert saved_choice["answer"] == "B"
    assert saved_choice["source"] == "model"


@pytest.mark.parametrize("tool_name", ["AskUser", "askuser"])
def test_web_ask_user_end_to_end_records_tool_result(
    root, monkeypatch, tool_name
):
    import agents.web.agent_factory as factory
    from agents.core.config import Config as RealConfig
    from agents.core.llm_response import (
        LLMStreamChunk,
        LLMStreamChunkType,
        ToolCall,
    )

    class AskThenAnswerLLM:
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
                        arguments=json.dumps(options_args()),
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

    monkeypatch.setattr(factory, "HelloAgentsLLM", AskThenAnswerLLM)
    monkeypatch.setattr(
        factory, "Config",
        lambda **kwargs: RealConfig(
            trace_dir=str(root.parent / "traces"), **kwargs
        ),
    )
    session = WebSession(root, BindConfig())

    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            assert http.post(
                "/api/workspaces", json={"path": "proj"}
            ).status_code == 200
            assert http.post(
                "/api/chat", json={"text": "问"}
            ).status_code == 202
            events = read_until(base, has_pending_choice)
            choice = find_choice(_flatten(events), done=False)
            assert choice is not None

            assert http.post("/api/choice", json={
                "id": choice["id"], "action": "select", "value": "B",
            }).status_code == 200
            wait_idle(session)

            history = session.agent.history_manager.get_history()
            tool_messages = [m for m in history if m.role == "tool"]
            assert tool_messages[-1].content == "B"

            final_events = session.event_snapshot()[0]
            assert find_choice(final_events, done=True)["answer"] == "B"
            assert not any(
                event.get("type") == "tool"
                and str(event.get("name", "")).lower() == "askuser"
                for event in final_events
            )
        finally:
            http.close()
            session.shutdown()
