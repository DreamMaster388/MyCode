"""mock 的生成→判分自动串联。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.store import MockSettings

INSTANCE = {
    "instance_id": "demo__1",
    "problem_statement": "fix it",
    "image": "demo:latest",
}


def _client(tmp_path, auto_chain=True):
    app = create_app(
        MockSettings(
            results_dir=tmp_path,
            claim_poll_timeout=0.05,
            lease_seconds=1.0,
            auto_chain=auto_chain,
        )
    )
    return TestClient(app), app


def _claim(client):
    return client.post(
        "/api/tasks/claim",
        json={"worker_id": "w1", "executors": ["swebench_generate", "swebench_judge"]},
    )


def test_successful_generate_enqueues_judge(tmp_path):
    client, app = _client(tmp_path)
    generate_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=INSTANCE,
    )
    assert _claim(client).json()["task_id"] == generate_id
    completed = client.post(
        f"/api/tasks/{generate_id}/complete",
        json={
            "worker_id": "w1",
            "status": "ok",
            "result": {"status": "ok", "model_patch": "diff --git a/x b/x\n"},
        },
    )
    judge_id = completed.json()["judge_task_id"]

    judge = _claim(client).json()

    assert judge["task_id"] == judge_id
    assert judge["executor"] == "swebench_judge"
    assert judge["agent_config_id"] == "full"
    assert judge["payload"]["instance_id"] == "demo__1"
    assert judge["payload"]["model_patch"] == "diff --git a/x b/x\n"
    stored = json.loads((tmp_path / f"{generate_id}.json").read_text())
    assert stored["judge_task_id"] == judge_id


def test_failed_generate_does_not_enqueue_judge(tmp_path):
    client, app = _client(tmp_path)
    generate_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=INSTANCE,
    )
    _claim(client)
    client.post(
        f"/api/tasks/{generate_id}/complete",
        json={"worker_id": "w1", "status": "error", "result": {"status": "error"}},
    )

    assert _claim(client).status_code == 204


def test_auto_chain_can_be_disabled(tmp_path):
    client, app = _client(tmp_path, auto_chain=False)
    generate_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=INSTANCE,
    )
    _claim(client)
    client.post(
        f"/api/tasks/{generate_id}/complete",
        json={
            "worker_id": "w1",
            "status": "ok",
            "result": {"status": "ok", "model_patch": "diff"},
        },
    )

    assert _claim(client).status_code == 204


def test_duplicate_complete_does_not_enqueue_twice(tmp_path):
    client, app = _client(tmp_path)
    generate_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=INSTANCE,
    )
    _claim(client)
    body = {
        "worker_id": "w1",
        "status": "ok",
        "result": {"status": "ok", "model_patch": "diff"},
    }
    client.post(f"/api/tasks/{generate_id}/complete", json=body)
    client.post(f"/api/tasks/{generate_id}/complete", json=body)

    judge = _claim(client)
    assert judge.status_code == 200
    assert _claim(client).status_code == 204
