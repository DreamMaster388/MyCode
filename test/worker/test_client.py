"""真实 HTTP 客户端对 mock AgentLab 的端到端契约。"""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest
import uvicorn

from worker.client import (
    AgentLabClient,
    AgentLabLeaseLost,
    AgentLabNotFound,
)
from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.store import MockSettings

PAYLOAD = {
    "instance_id": "demo__1",
    "problem_statement": "fix it",
    "image": "demo:latest",
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def mock_server(tmp_path):
    settings = MockSettings(
        results_dir=tmp_path,
        claim_poll_timeout=0.1,
        lease_seconds=0.3,
        auto_chain=False,
    )
    app = create_app(settings)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.01)
    else:
        raise RuntimeError("mock server did not start")
    yield app, f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def _client(url: str) -> AgentLabClient:
    return AgentLabClient(
        url,
        request_timeout=5.0,
        claim_poll_timeout=0.5,
    )


def test_client_claim_heartbeat_complete(mock_server):
    app, url = mock_server
    client = _client(url)

    assert client.claim("w1", ["swebench_generate"]) is None

    task_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=PAYLOAD,
    )
    task = client.claim("w1", ["swebench_generate"])
    assert task is not None
    assert task.task_id == task_id
    assert task.agent_config_id == "full"
    assert task.executor == "swebench_generate"
    assert task.payload["instance_id"] == "demo__1"

    lease = client.heartbeat(task.task_id, "w1")
    assert lease["lease_seconds"] == pytest.approx(0.3)

    client.complete(task.task_id, "w1", "ok", {"status": "ok", "answer": 1})
    stored = json.loads((app.state.settings.results_dir / f"{task_id}.json").read_text())
    assert stored["status"] == "ok"
    assert stored["result"]["answer"] == 1


def test_client_capability_mismatch_returns_none(mock_server):
    app, url = mock_server
    app.state.store.submit(
        agent_config_id="full",
        executor="swebench_judge",
        payload=PAYLOAD,
    )

    assert _client(url).claim("w1", ["swebench_generate"]) is None


def test_client_maps_404_and_410(mock_server):
    app, url = mock_server
    client = _client(url)

    with pytest.raises(AgentLabNotFound):
        client.heartbeat("missing", "w1")

    task_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=PAYLOAD,
    )
    client.claim("w1", ["swebench_generate"])
    time.sleep(0.4)

    with pytest.raises(AgentLabLeaseLost):
        client.heartbeat(task_id, "w1")
    with pytest.raises(AgentLabLeaseLost):
        client.complete(task_id, "w1", "ok", {"status": "ok"})
