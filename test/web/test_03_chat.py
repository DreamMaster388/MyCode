"""03 对话与事件增量：HTTP + SSE 契约 seam。"""
import contextlib
import io
import json
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from agents.core.streaming import StreamEvent, StreamEventType
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession


# ---------------- seam 一：HTTP 契约 ----------------
class ScriptedAgent:
    """按脚本产生事件与输出的替身 agent。"""

    def __init__(self, gate: threading.Event | None = None):
        self.gate = gate
        self.finalize_calls = 0

    def finalize_trace(self):
        self.finalize_calls += 1

    @property
    def mode_guard(self):
        from agents.core.mode import ModeGuard

        return ModeGuard()

    def stream_run(self, text):
        yield StreamEvent.create(StreamEventType.THINKING, "CodingAgent",
                                 text="先想想", step=1)
        yield StreamEvent.create(StreamEventType.LLM_CHUNK, "CodingAgent",
                                 text="答案", step=1)
        if self.gate is not None:
            self.gate.wait(timeout=30)
            yield StreamEvent.create(StreamEventType.LLM_CHUNK, "CodingAgent",
                                     text="续答", step=1)
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "CodingAgent",
                                 status="success", final_text="答案", step=1)


@pytest.fixture
def workspace_root(tmp_path):
    root = tmp_path / "startup"
    (root / "proj").mkdir(parents=True)
    return root


def make_session(root, agent):
    return WebSession(root, BindConfig(), agent_builder=lambda ws, handler: agent)


def parse_sse(blocks):
    events = []
    for block in blocks:
        event_name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if event_name:
            events.append((event_name, data))
    return events


@contextlib.contextmanager
def live_server(session):
    """TestClient 会缓冲整条响应，SSE 只能用真实监听验证。"""
    config = uvicorn.Config(create_app(session), host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise AssertionError("uvicorn 未能在超时内启动")
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def read_until(base, predicate, client=None, timeout=8.0):
    """读取 SSE 直到 predicate(events) 为真。"""
    events = []
    deadline = time.time() + timeout
    own_client = client is None
    client = client or httpx.Client(base_url=base, timeout=timeout)
    try:
        with client.stream("GET", "/api/stream") as resp:
            assert resp.status_code == 200
            pending = ""
            for chunk in resp.iter_text():
                pending += chunk
                while "\n\n" in pending:
                    block, pending = pending.split("\n\n", 1)
                    events.extend(parse_sse([block]))
                    if predicate(events):
                        return events
                if time.time() > deadline:
                    raise AssertionError(f"等待事件超时，已收到: {events}")
    finally:
        if own_client:
            client.close()
    raise AssertionError(f"流提前结束，已收到: {events}")


def read_until_after_snapshot(base, trigger, predicate, timeout=8.0):
    """先订阅到 snapshot，再触发变更，避免用 sleep 赌流已就绪。"""
    events = []
    result = {}
    thread = None

    def run():
        try:
            result["response"] = trigger()
        except Exception as exc:  # noqa: BLE001 - 传递给主线程断言
            result["error"] = exc

    deadline = time.time() + timeout
    with httpx.stream("GET", f"{base}/api/stream", timeout=timeout) as resp:
        assert resp.status_code == 200
        pending = ""
        for chunk in resp.iter_text():
            pending += chunk
            while "\n\n" in pending:
                block, pending = pending.split("\n\n", 1)
                events.extend(parse_sse([block]))
                if thread is None and any(name == "snapshot" for name, _ in events):
                    thread = threading.Thread(target=run, daemon=True)
                    thread.start()
                if predicate(events):
                    if thread is not None:
                        thread.join(timeout=5)
                        assert not thread.is_alive()
                    if "error" in result:
                        raise result["error"]
                    assert result["response"].status_code == 200
                    return events
            assert time.time() < deadline, f"等待事件超时，已收到: {events}"
    raise AssertionError(f"流提前结束，已收到: {events}")


def wait_idle(client, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if client.get("/api/state").json()["running"] is False:
            return
        time.sleep(0.02)
    raise AssertionError("run 未在超时内结束")


def wait_idle_http(base, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if httpx.get(f"{base}/api/state", timeout=2).json()["running"] is False:
            return
        time.sleep(0.02)
    raise AssertionError("run 未在超时内结束")


def test_chat_without_workspace_is_rejected(workspace_root):
    session = make_session(workspace_root, ScriptedAgent())
    resp = TestClient(create_app(session)).post("/api/chat", json={"text": "你好"})
    assert resp.status_code == 409


def test_chat_streams_incremental_output(workspace_root):
    gate = threading.Event()
    agent = ScriptedAgent(gate)
    session = make_session(workspace_root, agent)
    with live_server(session) as base:
        client = httpx.Client(base_url=base, timeout=8)
        try:
            client.post("/api/workspaces", json={"path": "proj"})
            assert client.post("/api/chat", json={"text": "跑一下"}).status_code == 202

            events = []
            with client.stream("GET", "/api/stream") as resp:
                pending = ""
                deadline = time.time() + 8
                for chunk in resp.iter_text():
                    pending += chunk
                    while "\n\n" in pending:
                        block, pending = pending.split("\n\n", 1)
                        events.extend(parse_sse([block]))
                    if any(name == "snapshot" for name, _ in events):
                        gate.set()
                    if any(
                        name == "patch"
                        and data.get("op") == "append"
                        and "续答" in data.get("text", "")
                        for name, data in events
                    ):
                        break
                    if any(name == "state" and data["state"]["running"] is False for name, data in events):
                        break
                    assert time.time() < deadline, f"未收到增量输出: {events}"
            assert any(
                name == "patch"
                and data.get("op") == "append"
                and "续答" in data.get("text", "")
                for name, data in events
            )
        finally:
            client.close()
    assert session.running is False


def test_stream_replays_existing_output_to_new_connection(workspace_root):
    agent = ScriptedAgent()
    session = make_session(workspace_root, agent)
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    with live_server(session) as base:
        http = httpx.Client(base_url=base, timeout=8)
        try:
            http.post("/api/chat", json={"text": "跑一下"})
            wait_idle_http(base)
            events = read_until(base, lambda evs: any(n == "snapshot" for n, _ in evs), client=http)
        finally:
            http.close()

    snapshot = [data for name, data in events if name == "snapshot"][0]
    events = snapshot["events"]
    assert any(event["type"] == "thinking" and "先想想" in event.get("text", "")
               for event in events)
    assert any(event["type"] == "assistant" and event.get("text") == "答案"
               for event in events)
    assert snapshot["event_cursor"] >= len(events)


def test_running_state_blocks_second_submission(workspace_root):
    gate = threading.Event()
    session = make_session(workspace_root, ScriptedAgent(gate))
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})

    first = client.post("/api/chat", json={"text": "第一条"})
    assert first.status_code == 202
    deadline = time.time() + 5
    while not client.get("/api/state").json()["running"]:
        assert time.time() < deadline
        time.sleep(0.02)

    second = client.post("/api/chat", json={"text": "第二条"})
    assert second.status_code == 409
    assert client.get("/api/state").json()["running"] is True

    blocked_switch = client.post("/api/workspaces", json={"path": "proj"})
    assert blocked_switch.status_code == 409

    gate.set()
    wait_idle(client)


def test_empty_message_is_rejected(workspace_root):
    session = make_session(workspace_root, ScriptedAgent())
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    resp = client.post("/api/chat", json={"text": "   "})
    assert resp.status_code == 400


class ExplodingAgent:
    def finalize_trace(self):
        pass

    @property
    def mode_guard(self):
        from agents.core.mode import ModeGuard

        return ModeGuard()

    def stream_run(self, text):
        raise RuntimeError("boom")
        yield  # pragma: no cover


def test_run_exception_is_reported_to_browser_not_terminal(workspace_root):
    import io
    import sys

    session = WebSession(workspace_root, BindConfig(),
                         agent_builder=lambda ws, handler: ExplodingAgent())
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})

    terminal = io.StringIO()
    original = sys.stdout
    sys.stdout = terminal
    try:
        assert client.post("/api/chat", json={"text": "跑一下"}).status_code == 202
        wait_idle(client)
    finally:
        sys.stdout = original

    assert terminal.getvalue() == ""
    events = session.event_snapshot()[0]
    errors = [event for event in events if event["type"] == "error"]
    assert any("boom" in event["text"] for event in errors)


def test_event_snapshot_and_patches_have_no_gap(workspace_root):
    """快照与游标来自同一临界区：之后创建的事件必须作为补丁补发。"""
    session = WebSession(workspace_root, BindConfig(), agent_builder=lambda ws, h: None)
    session.add_workspace("proj")

    events, seq, epoch = session.event_snapshot()
    session._record_event({"type": "user", "text": "A"})
    patches, new_seq, new_epoch = session.event_patches(seq, epoch)

    assert events == []
    assert new_epoch == epoch
    assert [patch["op"] for patch in patches] == ["create"]
    assert patches[0]["event"]["text"] == "A"
    assert new_seq == seq + 1
