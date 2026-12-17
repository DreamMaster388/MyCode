"""07 会话持久化：适配器 seam 与重启恢复的 HTTP 契约。"""
import json
import shutil
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from agents.context.history import HistoryManager
from agents.core.message import Message
from agents.web.app import create_app
from agents.web.session import BindConfig, WebSession
from agents.web.store import SessionCorrupt, SessionStore
from test_06_sessions import (
    Builder,
    current_state,
    make_client,
    select,
    send,
    sessions_of,
)


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "startup"
    (base / "proj").mkdir(parents=True)
    return base


# ---------------- seam 二：持久化适配器 ----------------
def test_full_raw_history_round_trips(tmp_path):
    store = SessionStore(tmp_path)
    manager = HistoryManager()
    manager.append(Message("问题", "user"))
    assistant = Message(
        "调用工具",
        "assistant",
        id=1,
        tool_calls=[{
            "id": "c1",
            "type": "function",
            "function": {"name": "Read", "arguments": "{}"},
        }],
        timestamp=datetime(2025, 1, 2, 3, 4, 5),
        metadata={"note": "保留"},
    )
    manager.append(assistant)
    manager.append(Message("工具结果", "tool", tool_call_id="c1"))
    manager.append(Message("摘要", "summary", replace=[0, 1]))

    payload = {
        "version": 2,
        "session_id": "s-1",
        "workspace": "proj",
        "title": "标题",
        "created_at": "2025-01-02T03:04:05",
        "updated_at": "2025-01-02T04:05:06",
        "history": manager.to_dict(),
        "events": [
            {"id": "e1", "type": "user", "text": "问题"},
            {"id": "e2", "type": "assistant", "step": 1, "text": "回答"},
        ],
    }
    store.save("proj", payload)

    loaded = store.load("proj", "s-1")
    assert loaded == payload
    restored = HistoryManager()
    restored.load_from_dict(loaded["history"])
    messages = restored.get_history()
    assert [message.id for message in messages] == [0, 1, 2, 3]
    assert messages[1].tool_calls == assistant.tool_calls
    assert messages[1].timestamp == assistant.timestamp
    assert messages[1].metadata == {"note": "保留"}
    assert messages[2].tool_call_id == "c1"
    assert messages[3].replace == [0, 1]
    assert restored.to_dict()["next_id"] == 4


def test_workspace_index_round_trips_and_paths_are_stable(tmp_path):
    store = SessionStore(tmp_path)
    store.save_index(["proj", "nested/dir"])

    assert store.load_index() == ["proj", "nested/dir"]
    assert store.workspace_dir("proj") == store.workspace_dir("proj")
    assert store.workspace_dir("proj") != store.workspace_dir("nested/dir")


def test_corrupt_session_file_is_listed_as_unopenable(tmp_path):
    store = SessionStore(tmp_path)
    directory = store.workspace_dir("proj")
    directory.mkdir(parents=True)
    (directory / "broken.json").write_text("{not json", encoding="utf-8")

    metas = store.list_sessions("proj")
    assert len(metas) == 1
    assert metas[0]["id"] == "broken"
    assert metas[0]["unopenable"] is True
    assert metas[0]["title"] == "无法读取的会话"
    with pytest.raises(SessionCorrupt):
        store.load("proj", "broken")


def test_save_leaves_no_temp_file(tmp_path):
    store = SessionStore(tmp_path)
    store.save("proj", {
        "version": 2, "session_id": "s-1", "title": "t",
        "created_at": "", "updated_at": "", "history": {}, "events": [],
    })
    files = [path.name for path in store.workspace_dir("proj").iterdir()]
    assert files == ["s-1.json"]


# ---------------- seam 一：重启恢复 ----------------
def restart(root, builder):
    return WebSession(root, BindConfig(), agent_builder=builder)


def test_restart_restores_workspace_session_and_events(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "第一轮")
    session_id = sessions_of(current_state(client))[0]["id"]
    first.shutdown()

    restarted = restart(root, Builder())
    state = restarted.snapshot()
    assert state["workspaces"] == ["proj"]
    assert state["current"] is None
    assert state["current_session"] is None
    items = state["sessions"][str(root / "proj")]
    assert [item["id"] for item in items] == [session_id]
    assert items[0]["title"] == "第一轮"
    assert items[0]["unopenable"] is False

    client = TestClient(create_app(restarted))
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 200
    events = restarted.event_snapshot()[0]
    assert any(event["type"] == "assistant" and event["text"] == "回答：第一轮"
               for event in events)
    history = restarted.agent.history_manager.get_history()
    assert [message.content for message in history] == ["第一轮", "回答：第一轮"]


def test_old_transcript_session_is_marked_unopenable(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "第一轮")
    session_id = sessions_of(current_state(client))[0]["id"]
    first.shutdown()

    path = _session_path(root, "proj", session_id)
    _write_session(path, lambda data: (
        data.update(version=1),
        data.pop("events", None),
        data.update(transcript="旧文本"),
    ))

    restarted = restart(root, Builder())
    items = restarted.snapshot()["sessions"][str(root / "proj")]
    assert items[0]["unopenable"] is True

    client = TestClient(create_app(restarted))
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 400
    assert "损坏" in resp.json()["detail"]


def test_restart_marks_corrupt_session_and_rejects_open(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "正常")
    first.shutdown()

    store = SessionStore(root)
    directory = store.workspace_dir("proj")
    (directory / "broken.json").write_text("{not json", encoding="utf-8")

    restarted = restart(root, Builder())
    items = restarted.snapshot()["sessions"][str(root / "proj")]
    broken = {item["id"]: item for item in items}["broken"]
    assert broken["unopenable"] is True

    client = TestClient(create_app(restarted))
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": "broken"},
    )
    assert resp.status_code == 400
    assert "损坏" in resp.json()["detail"]


def test_invalid_workspace_is_skipped_but_sessions_are_kept(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "保留")
    first.shutdown()

    shutil.rmtree(root / "proj")
    skipped = restart(root, Builder())
    assert skipped.snapshot()["workspaces"] == []
    assert "proj" in SessionStore(root).load_index()

    (root / "proj").mkdir()
    restored = restart(root, Builder())
    assert restored.snapshot()["workspaces"] == ["proj"]
    items = restored.snapshot()["sessions"][str(root / "proj")]
    assert [item["title"] for item in items] == ["保留"]


def test_save_failure_is_reported_and_memory_survives(root, monkeypatch):
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(session)
    select(client)
    send(client, session, "第一条")

    def explode(*args, **kwargs):
        raise OSError("磁盘已满")

    monkeypatch.setattr(session._store, "save", explode)
    send(client, session, "第二条")

    events = session.event_snapshot()[0]
    assert any(
        event["type"] == "error"
        and "会话保存失败" in event["text"]
        and "磁盘已满" in event["text"]
        for event in events
    )
    assert len(sessions_of(current_state(client))) == 1
    assert session.running is False


def test_readding_restored_missing_workspace_loads_existing_sessions(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "保留")
    first.shutdown()

    shutil.rmtree(root / "proj")
    session = WebSession(root, BindConfig(), agent_builder=Builder())
    assert session.snapshot()["workspaces"] == []

    (root / "proj").mkdir()
    client = make_client(session)
    state = client.post("/api/workspaces", json={"path": "proj"}).json()
    items = state["sessions"][str(root / "proj")]
    assert [item["title"] for item in items] == ["保留"]


def _session_path(root, workspace, session_id):
    return SessionStore(root).workspace_dir(workspace) / f"{session_id}.json"


def _write_session(path, mutate):
    data = json.loads(path.read_text(encoding="utf-8"))
    mutate(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_structural_corruption_is_rejected_without_moving_current(root):
    (root / "other").mkdir()
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "第一轮")
    session_id = sessions_of(current_state(client))[0]["id"]
    first.shutdown()
    path = _session_path(root, "proj", session_id)
    _write_session(path, lambda data: data["history"].update(next_id="not-a-number"))

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    assert client.post("/api/workspaces", json={"path": "other"}).status_code == 200

    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 400
    assert "损坏" in resp.json()["detail"]

    state = current_state(client)
    assert state["current"] == "other"
    assert state["draft"] is True
    assert state["sessions"][str(root / "proj")][0]["unopenable"] is True

    send(client, restarted, "污染")
    state = current_state(client)
    assert state["current"] == "other"
    assert [item["title"] for item in state["sessions"][str(root / "proj")]] == ["第一轮"]
    assert [item["title"] for item in state["sessions"][str(root / "other")]] == ["污染"]


def test_non_dict_history_is_treated_as_corrupt(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "第一轮")
    session_id = sessions_of(current_state(client))[0]["id"]
    first.shutdown()
    path = _session_path(root, "proj", session_id)
    _write_session(path, lambda data: data.update(history=[]))

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(restarted)
    resp = client.post(
        "/api/sessions/open",
        json={"workspace": "proj", "session_id": session_id},
    )
    assert resp.status_code == 400
    state = current_state(client)
    assert state["sessions"][str(root / "proj")][0]["unopenable"] is True


def test_timezone_updated_at_does_not_break_state(root):
    first = WebSession(root, BindConfig(), agent_builder=Builder())
    client = make_client(first)
    select(client)
    send(client, first, "A")
    first_id = sessions_of(current_state(client))[0]["id"]
    select(client)
    send(client, first, "B")
    second_id = sessions_of(current_state(client))[0]["id"]
    first.shutdown()

    _write_session(
        _session_path(root, "proj", first_id),
        lambda data: data.update(updated_at="2026-12-02T14:00:01+08:00"),
    )

    restarted = WebSession(root, BindConfig(), agent_builder=Builder())
    state = make_client(restarted).get("/api/state").json()
    assert {item["id"] for item in state["sessions"][str(root / "proj")]} == {first_id, second_id}
    assert restarted.snapshot()["workspaces"] == ["proj"]
