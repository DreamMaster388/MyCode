"""mock AgentLab 的 HTTP 契约：领取、续租、提交、租约与能力匹配。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from worker.mock_agent_lab.__main__ import _load_seed
from worker.mock_agent_lab.app import create_app
from worker.mock_agent_lab.schema import validate_task_payload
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
TASK = {
    "agent_config_id": "full",
    "executor": "swebench_generate",
    "payload": PAYLOAD,
}


def _client(tmp_path, **overrides):
    values = {
        "results_dir": tmp_path,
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


def _claim(client, executors=("swebench_generate",), wait_seconds=0.05):
    return client.post(
        "/api/tasks/claim",
        json={
            "worker_id": "w1",
            "executors": list(executors),
            "wait_seconds": wait_seconds,
        },
    )


def _complete(
    client,
    task_id,
    *,
    worker_id="w1",
    attempt=1,
    status="ok",
    result=None,
):
    if result is None:
        result = {"instance_id": INSTANCE_ID, "model_patch": "diff"}
    return client.post(
        f"/api/tasks/{task_id}/complete",
        json={
            "worker_id": worker_id,
            "attempt": attempt,
            "status": status,
            "result": result,
        },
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
    assert body["payload"]["instance_id"] == INSTANCE_ID
    assert body["attempt"] == 1
    assert body["lease_seconds"] == pytest.approx(1.0)


def test_claim_only_matches_advertised_executor(tmp_path):
    client, app = _client(tmp_path)
    _submit(
        app,
        executor="swebench_judge",
        agent_config_id=None,
        payload={**PAYLOAD, "model_patch": "diff"},
    )

    response = _claim(client, executors=("swebench_generate",))

    assert response.status_code == 204


def test_heartbeat_renews_and_counts(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    response = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 1},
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
        json={"worker_id": "w1", "attempt": 1},
    )
    complete = client.post(
        f"/api/tasks/{task_id}/complete",
        json={
            "worker_id": "w1",
            "attempt": 1,
            "status": "ok",
            "result": {"instance_id": INSTANCE_ID, "model_patch": "diff"},
        },
    )

    assert heartbeat.status_code == 410
    assert complete.status_code == 410


def test_unknown_task_returns_404(tmp_path):
    client, _ = _client(tmp_path)

    assert (
        client.post(
            "/api/tasks/nope/heartbeat",
            json={"worker_id": "w1", "attempt": 1},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/tasks/nope/complete",
            json={"worker_id": "w1", "attempt": 1, "status": "ok", "result": {}},
        ).status_code
        == 404
    )


def test_complete_persists_result_and_is_idempotent(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    first = _complete(client, task_id)
    second = _complete(
        client,
        task_id,
        status="error",
        result={"instance_id": INSTANCE_ID, "other": 2},
    )
    other_worker = _complete(client, task_id, worker_id="w2")

    assert first.status_code == 200
    assert second.status_code == 200
    assert other_worker.status_code == 410
    assert first.json()["judge_task_id"] is None
    assert second.json()["judge_task_id"] is None
    stored = json.loads((tmp_path / f"{task_id}.json").read_text())
    assert stored["status"] == "ok"
    assert stored["result"]["model_patch"] == "diff"
    assert "status" not in stored["result"]
    assert stored["heartbeat_count"] == 0
    assert app.state.store.get(task_id).status == "succeeded"

    heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 1},
    )
    assert heartbeat.status_code == 410


def test_wrong_worker_cannot_renew_or_complete(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client)

    heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w2", "attempt": 1},
    )
    complete = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w2", "attempt": 1, "status": "ok", "result": {}},
    )

    assert heartbeat.status_code == 409
    assert complete.status_code == 409


def test_long_poll_waits_for_new_task(tmp_path):
    client, app = _client(tmp_path)

    def submit_later():
        time.sleep(0.05)
        _submit(app)

    thread = threading.Thread(target=submit_later)
    thread.start()
    response = _claim(client, wait_seconds=0.3)
    thread.join()

    assert response.status_code == 200


def test_lease_expiry_requeues_and_rejects_old_attempt(tmp_path):
    client, app = _client(tmp_path, lease_seconds=0.05)
    task_id = _submit(app)

    first = _claim(client, wait_seconds=0)
    assert first.status_code == 200
    assert first.json()["attempt"] == 1
    time.sleep(0.07)

    second = _claim(client, wait_seconds=0)
    assert second.status_code == 200
    assert second.json()["task_id"] == task_id
    assert second.json()["attempt"] == 2

    old_heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 1},
    )
    old_complete = _complete(client, task_id, attempt=1)
    new_heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 2},
    )

    assert old_heartbeat.status_code == 410
    assert old_complete.status_code == 410
    assert new_heartbeat.status_code == 200


def test_third_expiry_exhausts_task_without_reclaim(tmp_path):
    client, app = _client(tmp_path, lease_seconds=0.05)
    task_id = _submit(app)

    for expected_attempt in (1, 2, 3):
        response = _claim(client, wait_seconds=0)
        assert response.status_code == 200
        assert response.json()["attempt"] == expected_attempt
        time.sleep(0.07)

    exhausted = _claim(client, wait_seconds=0)

    assert exhausted.status_code == 204
    assert app.state.store.get(task_id).status == "exhausted"


def test_attempt_conflict_is_409_and_completed_wrong_attempt_is_410(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client, wait_seconds=0)

    heartbeat = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 2},
    )
    complete = _complete(client, task_id, attempt=2)

    assert heartbeat.status_code == 409
    assert complete.status_code == 409

    assert _complete(client, task_id).status_code == 200
    assert _complete(client, task_id, attempt=2).status_code == 410


def test_request_validation_returns_400_with_detail(tmp_path):
    client, app = _client(tmp_path)

    invalid_claim = client.post(
        "/api/tasks/claim",
        json={"worker_id": "w1", "executors": []},
    )
    assert invalid_claim.status_code == 400
    assert "detail" in invalid_claim.json()

    task_id = _submit(app)
    _claim(client, wait_seconds=0)

    missing_attempt = client.post(
        f"/api/tasks/{task_id}/complete",
        json={"worker_id": "w1", "status": "ok", "result": {}},
    )
    string_attempt = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": "1"},
    )
    extra_field = client.post(
        f"/api/tasks/{task_id}/heartbeat",
        json={"worker_id": "w1", "attempt": 1, "extra": 1},
    )

    assert missing_attempt.status_code == 400
    assert string_attempt.status_code == 400
    assert extra_field.status_code == 400


def test_complete_validates_result_without_changing_task(tmp_path):
    client, app = _client(tmp_path)
    task_id = _submit(app)
    _claim(client, wait_seconds=0)

    missing_patch = _complete(
        client,
        task_id,
        result={"instance_id": INSTANCE_ID},
    )
    missing_instance = _complete(
        client,
        task_id,
        status="error",
        result={},
    )
    wrong_instance = _complete(
        client,
        task_id,
        result={"instance_id": "other", "model_patch": "diff"},
    )

    assert missing_patch.status_code == 400
    assert missing_instance.status_code == 400
    assert wrong_instance.status_code == 400
    task = app.state.store.get(task_id)
    assert task.status == "claimed"
    assert task.result is None

    assert _complete(client, task_id).status_code == 200


def test_judge_result_requires_boolean_resolved(tmp_path):
    client, app = _client(tmp_path)
    task_id = app.state.store.submit(
        agent_config_id=None,
        executor="swebench_judge",
        payload={**PAYLOAD, "model_patch": "diff"},
    )
    _claim(client, executors=("swebench_judge",), wait_seconds=0)

    missing = _complete(client, task_id, result={"instance_id": INSTANCE_ID})
    wrong_type = _complete(
        client,
        task_id,
        result={"instance_id": INSTANCE_ID, "resolved": "yes"},
    )
    accepted = _complete(
        client,
        task_id,
        result={"instance_id": INSTANCE_ID, "resolved": False},
    )

    assert missing.status_code == 400
    assert wrong_type.status_code == 400
    assert accepted.status_code == 200
    assert accepted.json()["judge_task_id"] is None


def test_submit_validates_payload_and_task_identity(tmp_path):
    _, app = _client(tmp_path)
    store = app.state.store

    missing_repo = {key: value for key, value in PAYLOAD.items() if key != "repo"}
    with pytest.raises(ValueError, match="repo"):
        store.submit(
            agent_config_id="full",
            executor="swebench_generate",
            payload=missing_repo,
        )

    with pytest.raises(ValueError, match="patch"):
        store.submit(
            agent_config_id="full",
            executor="swebench_generate",
            payload={**PAYLOAD, "patch": "diff"},
        )

    with pytest.raises(ValueError, match="agent_config_id"):
        store.submit(
            agent_config_id=None,
            executor="swebench_generate",
            payload=PAYLOAD,
        )

    with pytest.raises(ValueError, match="agent_config_id"):
        store.submit(
            agent_config_id="full",
            executor="swebench_judge",
            payload={**PAYLOAD, "model_patch": "diff"},
        )

    judge_id = store.submit(
        agent_config_id=None,
        executor="swebench_judge",
        payload={**PAYLOAD, "model_patch": ""},
    )
    assert store.get(judge_id) is not None


def test_config_endpoint_returns_seed_config_and_404(tmp_path):
    schema = {"tools": ["Bash"], "summary": {"enabled": True}}
    app = create_app(
        MockSettings(results_dir=tmp_path),
        initial_agent_configs={"cfg": schema},
    )
    client = TestClient(app)

    response = client.get("/api/agent-configs/cfg")
    missing = client.get("/api/agent-configs/missing")

    assert response.status_code == 200
    assert response.json() == {"agent_config_id": "cfg", "config": schema}
    assert missing.status_code == 404
    assert "detail" in missing.json()


def test_seed_loader_requires_configs_and_tasks(tmp_path):
    path = tmp_path / "seed.json"
    path.write_text(
        json.dumps(
            {
                "agent_configs": {"cfg": {"tools": ["Bash"]}},
                "tasks": [TASK],
            }
        ),
        encoding="utf-8",
    )

    configs, tasks = _load_seed(str(path))

    assert configs == {"cfg": {"tools": ["Bash"]}}
    assert tasks == [TASK]

    for old_seed in (TASK, [TASK]):
        path.write_text(json.dumps(old_seed), encoding="utf-8")
        with pytest.raises(ValueError):
            _load_seed(str(path))


def test_fixture_is_valid_generate_payload_without_patch():
    fixture = (
        Path(__file__).resolve().parents[2]
        / "worker"
        / "mock_agent_lab"
        / "fixtures"
        / "swebench-lite-astropy-12907.json"
    )
    payload = json.loads(fixture.read_text(encoding="utf-8"))

    assert "patch" not in payload
    validate_task_payload("swebench_generate", payload)
