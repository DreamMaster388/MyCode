"""03 对话与输出流：捕获适配器 seam + HTTP 契约 seam。"""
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
from agents.web.capture import OutputBuffer, capture_output
from agents.web.session import BindConfig, WebSession


# ---------------- seam 二：输出捕获适配器 ----------------
def test_write_without_newline_is_delivered_immediately():
    buffer = OutputBuffer()
    with capture_output(buffer):
        import sys

        sys.stdout.write("执行中")
    assert buffer.snapshot() == "执行中"


def test_multibyte_characters_are_not_split():
    buffer = OutputBuffer()
    with capture_output(buffer):
        import sys

        sys.stdout.write("中")
        sys.stdout.write("文")
    assert buffer.snapshot() == "中文"
    assert "\ufffd" not in buffer.snapshot()


def test_capture_keeps_order_and_leaves_terminal_silent():
    import sys

    buffer = OutputBuffer()
    terminal = io.StringIO()
    original = sys.stdout
    sys.stdout = terminal
    try:
        with capture_output(buffer):
            print("第一行")
            print("第二行", end="")
    finally:
        sys.stdout = original
    assert buffer.snapshot() == "第一行\n第二行"
    assert terminal.getvalue() == ""


def test_capture_restores_streams_and_increments_are_ordered():
    buffer = OutputBuffer()
    with capture_output(buffer):
        print("a", end="")
        first_seq = buffer.seq
        print("b", end="")
    text, seq, _ = buffer.since(0, buffer.epoch)
    assert text == "ab"
    assert seq > first_seq
    assert buffer.since(seq, buffer.epoch)[0] == ""


def test_clear_marks_epoch_for_reset():
    buffer = OutputBuffer()
    buffer.append("旧")
    epoch = buffer.epoch
    buffer.clear()
    text, _, new_epoch = buffer.since(0, epoch)
    assert new_epoch != epoch
    assert text == ""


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
        print("Executing tool: Read", flush=True)
        yield StreamEvent.create(StreamEventType.THINKING, "CodingAgent", text="先想想")
        yield StreamEvent.create(StreamEventType.LLM_CHUNK, "CodingAgent", text="答案")
        if self.gate is not None:
            self.gate.wait(timeout=30)
            yield StreamEvent.create(StreamEventType.LLM_CHUNK, "CodingAgent", text="续答")
        yield StreamEvent.create(StreamEventType.AGENT_FINISH, "CodingAgent",
                                 status="success", final_text="答案")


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
                    if any(name == "text" and "续答" in data["text"] for name, data in events):
                        break
                    if any(name == "state" and data["state"]["running"] is False for name, data in events):
                        break
                    assert time.time() < deadline, f"未收到增量输出: {events}"
            assert any(name == "text" and "续答" in data["text"] for name, data in events)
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
    assert "Executing tool" in snapshot["buffer"]
    assert "🧠" in snapshot["buffer"]
    assert "答案" in snapshot["buffer"]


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

    assert "[错误] boom" in session.output_text()
    assert "boom" not in terminal.getvalue()


def test_stream_snapshot_cursor_has_no_gap(workspace_root):
    """快照与游标来自同一临界区：快照之后追加的块必须以 text 帧补发。"""
    import asyncio

    from agents.web.app import _event_stream

    session = WebSession(workspace_root, BindConfig(), agent_builder=lambda ws, h: None)
    session.buffer.append("A")

    async def drive():
        gen = _event_stream(session)
        first = await gen.__anext__()
        session.buffer.append("B")
        frames = []
        try:
            frames.append(await asyncio.wait_for(gen.__anext__(), timeout=1))
        except asyncio.TimeoutError:
            pass
        await gen.aclose()
        return first, frames

    first, frames = asyncio.run(drive())
    assert "\"buffer\": \"A\"" in first
    assert any("B" in frame for frame in frames), "快照后追加的块没有被补发"
