"""mock AgentLab 的 HTTP 契约：领取、续租、提交、租约与能力匹配。"""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.store import MockSettings

TASK = {
    "agent_config_id": "full",
    "executor": "swebench_generate",
    "payload": {
        "instance_id": "demo__1",
        "problem_statement": "fix it",
        "image": "demo:latest",
    },
}


def _client(tmp_path, **overrides):
    values = {
        "results_dir": tmp_path,
        "claim_poll_timeout": 0.05,
        "lease_seconds": 1.0,
        "auto_chain": False,
    }
    values.update(overrides)
    app = create_app(MockSettings(**values))
    return TestClient(app), app


def _submit(app, **overrides):
    task = {**TASK, **overrides}
    return app.state.store.submit(
        agent_config_id=task["agent_config_id"],
        executor=task["executor"],
        payload=task["payload"],
    )


def _claim(client, executors=("swebench_generate",)):
    return client.post(
        "/api/tasks/claim",
        json={"worker_id": "w1", "executors": list(executors)},
    )


def test_claim_empty_queue_returns_204(tmp_path):
    client, _ = _client(tmp_path)

    response = _claim(client)

    assert response.status_code == 204


def test_claim_returns_task_envelope(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)

    response = _claim(client)

    assert response.status_code == 200
    body = response.json()
    assert body["task_id"] == task_id
    assert body["agent_config_id"] == "full"
    assert body["executor"] == "swebench_generate"
    assert body["payload"]["instance_id"] == "demo__1"
    assert body["lease_seconds"] == pytest.approx(1.0)


def test_claim_only_matches_advertised_executor(tmp_path):
    client, app = _client(tmp_path)
    _submit(app, executor="swebench_judge")

    response = _claim(client, executors=("swebench_generate",))

    assert response.status_code == 204


def test_heartbeat_renews_and_counts(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    response = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1"},
    )

    assert response.status_code == 200
    assert response.json()["lease_seconds"] == pytest.approx(1.0)
    assert app.state.store.get(task_id).heartbeat_count == 1


def test_heartbeat_and_complete_after_expiry_return_410(tmp_path):
    client, app = _client(tmp_path, lease_seconds=0.05)
    task_id = _submit(app)
    _claim(client)
    time.sleep(0.1)

    heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1"},
    )
    complete = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w1", "status": "ok", "result": {"status": "ok"}},
    )

    assert heartbeat.status_code == 410
    assert complete.status_code == 410


def test_unknown_task_returns_404(tmp_path):
    client, _ = _client(tmp_path)

    assert client.post("/api/tasks/nope/heartbeat", json={"worker_id": "w1"}).status_code == 404
    assert (
        client.post(
            "/api/tasks/nope/complete",
            json={"worker_id": "w1", "status": "ok", "result": {}},
        ).status_code
        == 404
    )


def test_complete_persists_result_and_is_idempotent(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    first = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w1", "status": "ok", "result": {"status": "ok", "answer": 1}},
    )
    second = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w1", "status": "error", "result": {"status": "error", "answer": 2}},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    stored = json.loads((tmp_path / f"{task_id}.json").read_text())
    assert stored["status"] == "ok"
    assert stored["result"]["answer"] == 1
    assert stored["heartbeat_count"] == 0
    assert app.state.store.get(task_id).status == "completed"


def test_wrong_worker_cannot_renew_or_complete(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    heartbeat = client.post(f"/api/tasks/{task_id}/heartbeat", json={"worker_id": "w2"})
    complete = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w2", "status": "ok", "result": {}},
    )

    assert heartbeat.status_code == 409
    assert complete.status_code == 409


def test_long_poll_waits_for_new_task(tmp_path):
    client, app = _client(tmp_path, claim_poll_timeout=0.3)

    def submit_later():
        time.sleep(0.05)
        _submit(app)

    thread = threading.Thread(target=submit_later)
    thread.start()
    response = _claim(client)
    thread.join()

    assert response.status_code == 200
