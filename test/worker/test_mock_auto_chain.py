"""mock 的生成→判分自动串联。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.store import MockSettings

INSTANCE = {
    "instance_id": "demo__repo-1",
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


def _client(tmp_path, auto_chain=True):
    app = create_app(
        MockSettings(
            results_dir=tmp_path,
            lease_seconds=1.0,
            auto_chain=auto_chain,
        )
    )
    return TestClient(app), app


def _claim(client):
    return client.post(
        "/api/tasks/claim",
        json={
            "worker_id": "w1",
            "executors": ["swebench_generate", "swebench_judge"],
            "wait_seconds": 0,
        },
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
            "attempt": 1,
            "status": "ok",
            "result": {
                "instance_id": "demo__repo-1",
                "model_patch": "diff --git a/x b/x\n",
            },
        },
    )
    judge_id = completed.json()["judge_task_id"]

    judge = _claim(client).json()

    assert judge["task_id"] == judge_id
    assert judge["executor"] == "swebench_judge"
    assert judge["agent_config_id"] is None
    assert judge["payload"]["instance_id"] == "demo__repo-1"
    assert judge["payload"]["model_patch"] == "diff --git a/x b/x\n"
    assert set(judge["payload"]) == set(INSTANCE) | {"model_patch"}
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
        json={
            "worker_id": "w1",
            "attempt": 1,
            "status": "error",
            "result": {"instance_id": "demo__repo-1"},
        },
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
            "attempt": 1,
            "status": "ok",
            "result": {"instance_id": "demo__repo-1", "model_patch": "diff"},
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
        "attempt": 1,
        "status": "ok",
        "result": {"instance_id": "demo__repo-1", "model_patch": "diff"},
    }
    first = client.post(f"/api/tasks/{generate_id}/complete", json=body)
    duplicate = {
        **body,
        "result": {"instance_id": "demo__repo-1"},
    }
    second = client.post(f"/api/tasks/{generate_id}/complete", json=duplicate)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["judge_task_id"] == second.json()["judge_task_id"]
    judge = _claim(client)
    assert judge.status_code == 200
    assert _claim(client).status_code == 204


def test_empty_patch_enqueues_judge(tmp_path):
    client, app = _client(tmp_path)
    generate_id = app.state.store.submit(
        agent_config_id="full",
        executor="swebench_generate",
        payload=INSTANCE,
    )
    _claim(client)
    completed = client.post(
        f"/api/tasks/{generate_id}/complete",
        json={
            "worker_id": "w1",
            "attempt": 1,
            "status": "ok",
            "result": {"instance_id": "demo__repo-1", "model_patch": ""},
        },
    )

    assert completed.status_code == 200
    judge = _claim(client)
    assert judge.status_code == 200
    assert judge.json()["payload"]["model_patch"] == ""


def test_judge_completion_does_not_enqueue(tmp_path):
    client, app = _client(tmp_path)
    judge_id = app.state.store.submit(
        agent_config_id=None,
        executor="swebench_judge",
        payload={**INSTANCE, "model_patch": "diff"},
    )
    _claim(client)
    completed = client.post(
        f"/api/tasks/{judge_id}/complete",
        json={
            "worker_id": "w1",
            "attempt": 1,
            "status": "ok",
            "result": {"instance_id": "demo__repo-1", "resolved": True},
        },
    )

    assert completed.status_code == 200
    assert completed.json()["judge_task_id"] is None
    assert _claim(client).status_code == 204
