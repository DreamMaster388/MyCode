"""真实 HTTP 客户端对 mock AgentLab 的端到端契约。"""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest
import requests
import uvicorn

from worker.client import (
    AgentLabClient,
    AgentLabInternalError,
    AgentLabLeaseLost,
    AgentLabNotFound,
)
from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.store import MockSettings

INSTANCE_ID = "demo__repo-1"
PAYLOAD = {
    "instance_id": INSTANCE_ID,
    "image": "demo:latest",
    "problem_statement": "fix it",
    "eval_script": "#!/bin/bash\n",
    "test_patch": "",
    "FAIL_TO_PASS": [],
    "PASS_TO_PASS": [],
    "repo": "demo/repo",
    "version": "1.0",
    "log_parser": "parse_log_demo",
    "eval_type": "pass_and_fail",
    "base_commit": "abc",
    "environment_setup_commit": "def",
    "created_at": "2022-03-03T15:14:54Z",
    "difficulty": "",
    "hints_text": "",
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def mock_server(tmp_path):
    settings = MockSettings(
        results_dir=tmp_path,
        lease_seconds=0.3,
        auto_chain=False,
    )
    app = create_app(settings)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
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
    )


def test_client_claim_heartbeat_complete(mock_server):
    app, url = mock_server
    client = _client(url)

    assert client.claim("w1", ["swebench_generate"], wait_seconds=0) is None

    task_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=PAYLOAD,
    )
    task = client.claim("w1", ["swebench_generate"], wait_seconds=0)
    assert task is not None
    assert task.task_id == task_id
    assert task.agent_config_id == "full"
    assert task.executor == "swebench_generate"
    assert task.payload["instance_id"] == INSTANCE_ID
    assert task.attempt == 1

    lease = client.heartbeat(task.task_id, "w1", task.attempt)
    assert lease["lease_seconds"] == pytest.approx(0.3)

    completed = client.complete(
        task.task_id,
        "w1",
        task.attempt,
        "ok",
        {"instance_id": INSTANCE_ID, "model_patch": "diff"},
    )
    assert completed == {"accepted": True, "judge_task_id": None}
    stored = json.loads((app.state.settings.results_dir / f"{task_id}.json").read_text())
    assert stored["status"] == "ok"
    assert stored["result"]["model_patch"] == "diff"
    assert "status" not in stored["result"]


def test_client_capability_mismatch_returns_none(mock_server):
    app, url = mock_server
    app.state.store.submit(
        agent_config_id=None,
        executor="swebench_judge",
        payload={**PAYLOAD, "model_patch": "diff"},
    )

    assert _client(url).claim("w1", ["swebench_generate"], wait_seconds=0) is None


def test_client_maps_404_and_410(mock_server):
    app, url = mock_server
    client = _client(url)

    with pytest.raises(AgentLabNotFound):
        client.heartbeat("missing", "w1", 1)

    task_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=PAYLOAD,
    )
    task = client.claim("w1", ["swebench_generate"], wait_seconds=0)
    assert task is not None
    time.sleep(0.4)

    with pytest.raises(AgentLabLeaseLost):
        client.heartbeat(task_id, "w1", task.attempt)
    with pytest.raises(AgentLabLeaseLost):
        client.complete(task_id, "w1", task.attempt, "ok", {"answer": 1})


def test_client_maps_500_to_non_retryable_error(monkeypatch):
    response = requests.Response()
    response.status_code = 500
    response._content = b'{"detail": "missing result validator"}'
    response.headers["Content-Type"] = "application/json"
    monkeypatch.setattr("worker.client.requests.post", lambda *args, **kwargs: response)

    with pytest.raises(AgentLabInternalError) as exc_info:
        AgentLabClient("http://127.0.0.1:1").complete(
            "task",
            "worker",
            1,
            "ok",
            {"instance_id": "x"},
        )

    assert exc_info.value.retryable is False


def test_client_fetches_agent_config(mock_server):
    app, url = mock_server
    app.state.store.register_agent_config("cfg", {"tools": ["Bash"]})
    client = _client(url)

    assert client.get_agent_config("cfg") == {
        "agent_config_id": "cfg",
        "config": {"tools": ["Bash"]},
    }
    with pytest.raises(AgentLabNotFound):
        client.get_agent_config("missing")
