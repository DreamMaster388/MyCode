"""页面事件流与 SSE 增量（Seam A / 记录层）。"""
import threading
import time

import httpx
import pytest

from agents.core.mode import ModeGuard
from agents.core.streaming import StreamEvent, StreamEventType
from agents.web.app import create_app
from agents.web.events import EventLog
from agents.web.session import BindConfig, WebSession
from test_03_chat import live_server, parse_sse


class ScriptedAgent:
    def __init__(self, script, guard=None):
        self._script = script
        self.guard = guard or ModeGuard()

    @property
    def mode_guard(self):
        return self.guard

    def finalize_trace(self):
        pass

    def stream_run(self, text):
        yield from self._script()


def make_session(root, agent):
    return WebSession(root, BindConfig(), agent_builder=lambda ws, handler: agent)


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


def _wait_idle(session, timeout=5.0):
    deadline = time.time() + timeout
    while session.running:
        assert time.time() < deadline, "run 未在超时内结束"
        time.sleep(0.01)


def _step_event(event_type, step, **data):
    return StreamEvent.create(event_type, "CodingAgent", step=step, **data)


# ------------------------------------------------------------------ 记录层 --

def test_event_log_assigns_ids_and_tracks_creation_and_update():
    log = EventLog()
    created = log.create({"type": "tool", "result": "", "done": False})

    assert created["id"]
    log.update(created["id"], {"result": "ok", "done": True})

    events, seq, epoch = log.snapshot_with_cursor()
    assert [event["id"] for event in events] == [created["id"]]
    assert events[0]["result"] == "ok"
    assert events[0]["done"] is True

    patches, new_seq, new_epoch = log.since(0, epoch)
    assert [patch["op"] for patch in patches] == ["create", "update"]
    assert new_seq == seq
    assert new_epoch == epoch


def test_event_log_clear_starts_new_epoch():
    log = EventLog()
    log.create({"type": "user", "text": "hi"})
    epoch = log.epoch

    log.clear()

    events, seq, new_epoch = log.snapshot_with_cursor()
    assert events == []
    assert seq == 0
    assert new_epoch != epoch


def test_session_records_user_thinking_assistant_and_tool_events(root):
    def script():
        yield _step_event(StreamEventType.THINKING, 1, text="想")
        yield _step_event(StreamEventType.LLM_CHUNK, 1, text="正文")
        yield _step_event(StreamEventType.TOOL_CALL_START, 1,
                          tool_call_id="c1", tool_name="Read",
                          args={"path": "a.py"})
        yield _step_event(StreamEventType.TOOL_CALL_FINISH, 1,
                          tool_call_id="c1", tool_name="Read",
                          result="文件内容")
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "CodingAgent",
                                 status="success", final_text="正文")

    session = make_session(root, ScriptedAgent(script))
    session.add_workspace("proj")
    session.submit("跑一下")
    _wait_idle(session)

    events, _, _ = session.event_snapshot()
    types = [event["type"] for event in events]
    assert types[0] == "user"
    assert "thinking" in types
    assert "assistant" in types
    tool = next(event for event in events if event["type"] == "tool")
    assert tool["name"] == "Read"
    assert tool["args"] == {"path": "a.py"}
    assert tool["result"] == "文件内容"
    assert tool["done"] is True
    assert tool["step"] == 1


def test_command_output_becomes_command_event(root):
    session = make_session(root, ScriptedAgent(lambda: iter(())))
    session.add_workspace("proj")
    session.submit("/mode plan")
    _wait_idle(session)

    events, _, _ = session.event_snapshot()
    types = [event["type"] for event in events]
    assert "user" in types
    command = next(event for event in events if event["type"] == "command")
    assert "模式已切换为 plan" in command["text"]


def test_agent_error_is_recorded_once(root):
    def script():
        yield _step_event(StreamEventType.ERROR, 1, text="[出错] 模型挂了")
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "CodingAgent",
                                 status="error", final_text="[出错] 模型挂了")

    session = make_session(root, ScriptedAgent(script))
    session.add_workspace("proj")
    session.submit("跑一下")
    _wait_idle(session)

    events, _, _ = session.event_snapshot()
    errors = [event for event in events if event["type"] == "error"]
    assert len(errors) == 1
    assert "模型挂了" in errors[0]["text"]


# ------------------------------------------------------------------ SSE -----

def test_sse_snapshot_and_patch_carry_events(root):
    gate = threading.Event()

    def script():
        yield _step_event(StreamEventType.TOOL_CALL_START, 1,
                          tool_call_id="c1", tool_name="Read",
                          args={"path": "a.py"})
        gate.wait(timeout=10)
        yield _step_event(StreamEventType.TOOL_CALL_FINISH, 1,
                          tool_call_id="c1", tool_name="Read",
                          result="文件内容")
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "CodingAgent",
                                 status="success", final_text="完成")

    session = make_session(root, ScriptedAgent(script))
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            http.post("/api/workspaces", json={"path": "proj"})
            http.post("/api/chat", json={"text": "跑一下"})
            seen = []
            with http.stream("GET", "/api/stream") as resp:
                pending = ""
                deadline = time.time() + 8
                for chunk in resp.iter_text():
                    pending += chunk
                    while "\n\n" in pending:
                        block, pending = pending.split("\n\n", 1)
                        seen.extend(parse_sse([block]))
                        snapshot = [data for name, data in seen if name == "snapshot"]
                        if snapshot and not gate.is_set():
                            assert any(
                                event["type"] == "tool"
                                for event in snapshot[0]["events"]
                            )
                            gate.set()
                        update = [
                            data for name, data in seen
                            if name == "patch"
                            and data.get("op") == "update"
                            and data["event"].get("done") is True
                        ]
                        if update:
                            return
                    assert time.time() < deadline, f"未收到工具更新: {seen}"
        finally:
            gate.set()
            http.close()
    pytest.fail("未收到工具更新事件")
