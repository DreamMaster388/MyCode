"""worker 主循环：领取、执行、续租、提交与失败语义。"""

from __future__ import annotations

import threading
import time

import pytest

from agents.core.app_config import ContainerSettings
from worker.config import (
    ExecutorsSettings,
    GenerateExecutorSettings,
    JudgeExecutorSettings,
    PlatformSettings,
    WorkerConfig,
)
from worker.protocol import (
    AgentLabBadRequest,
    AgentLabLeaseLost,
    AgentLabUnavailable,
    Task,
)
from worker.runtime import WorkerFatalError, WorkerRuntime


def _config(**overrides) -> WorkerConfig:
    values = {
        "platform": PlatformSettings(
            base_url="http://127.0.0.1:1",
            worker_id="w1",
            claim_poll_timeout=0.01,
            poll_interval=0.01,
            heartbeat_interval=0.01,
            request_timeout=1,
        ),
        "executors": ExecutorsSettings(
            swebench_generate=GenerateExecutorSettings(enabled=True),
            swebench_judge=JudgeExecutorSettings(enabled=False),
        ),
        "container": ContainerSettings(network="none", pull_timeout=10),
        "task_timeout": 30,
    }
    values.update(overrides)
    return WorkerConfig(**values)


class _FakeClient:
    def __init__(self, tasks=(), claim_errors=(), complete_errors=(), beat_errors=()):
        self.tasks = list(tasks)
        self.claim_errors = list(claim_errors)
        self.complete_errors = list(complete_errors)
        self.beat_errors = list(beat_errors)
        self.claims = []
        self.beats = []
        self.completes = []
        self.on_claim = None

    def claim(self, worker_id, executors, poll_timeout=None):
        self.claims.append((worker_id, list(executors), poll_timeout))
        if self.on_claim is not None:
            self.on_claim(len(self.claims))
        if self.claim_errors:
            raise self.claim_errors.pop(0)
        return self.tasks.pop(0) if self.tasks else None

    def heartbeat(self, task_id, worker_id):
        self.beats.append((task_id, worker_id))
        if self.beat_errors:
            raise self.beat_errors.pop(0)
        return {"lease_seconds": 60}

    def complete(self, task_id, worker_id, status, result):
        self.completes.append((task_id, worker_id, status, result))
        if self.complete_errors:
            raise self.complete_errors.pop(0)
        return {"accepted": True}


class _FakeRegistry:
    def __init__(self, result=None, error=None, delay=0.0):
        self.result = result if result is not None else {"status": "ok", "answer": 1}
        self.error = error
        self.delay = delay
        self.calls = []

    @property
    def kinds(self):
        return ["swebench_generate"]

    def execute(self, kind, payload):
        self.calls.append((kind, payload))
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return dict(self.result)


def _task() -> Task:
    return Task(
        task_id="t1",
        agent_config_id="full",
        executor="swebench_generate",
        payload={"instance_id": "demo__1"},
    )


def _runtime(client, registry, config=None, **kwargs):
    return WorkerRuntime(
        client,
        registry,
        config or _config(),
        retry_delay=0,
        **kwargs,
    )


def test_run_once_executes_and_completes_with_heartbeat():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(delay=0.03)

    assert _runtime(client, registry).run_once() is True

    assert client.claims == [("w1", ["swebench_generate"], 0.01)]
    assert client.beats
    assert len(client.completes) == 1
    task_id, worker_id, status, result = client.completes[0]
    assert (task_id, worker_id, status) == ("t1", "w1", "ok")
    assert result["agent_config_id"] == "full"
    assert result["answer"] == 1


def test_run_once_returns_false_when_no_task():
    client = _FakeClient()

    assert _runtime(client, _FakeRegistry()).run_once() is False
    assert client.completes == []


def test_executor_exception_becomes_error_result():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(error=RuntimeError("boom"))

    assert _runtime(client, registry).run_once() is True

    _, _, status, result = client.completes[0]
    assert status == "error"
    assert "boom" in result["error"]
    assert result["agent_config_id"] == "full"


def test_registry_status_is_normalized_to_error():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(result={"status": "weird", "answer": 1})

    _runtime(client, registry).run_once()

    _, _, status, _ = client.completes[0]
    assert status == "error"


def test_complete_retries_transient_errors():
    client = _FakeClient(
        [_task()],
        complete_errors=[AgentLabUnavailable("x"), AgentLabUnavailable("y")],
    )

    assert _runtime(client, _FakeRegistry()).run_once() is True
    assert len(client.completes) == 3


def test_complete_gives_up_after_three_attempts():
    client = _FakeClient(
        [_task()],
        complete_errors=[AgentLabUnavailable("x")] * 3,
    )

    with pytest.raises(WorkerFatalError):
        _runtime(client, _FakeRegistry()).run_once()
    assert len(client.completes) == 3


def test_complete_4xx_is_not_retried():
    client = _FakeClient([_task()], complete_errors=[AgentLabBadRequest("bad")])

    with pytest.raises(WorkerFatalError):
        _runtime(client, _FakeRegistry()).run_once()
    assert len(client.completes) == 1


def test_claim_transient_error_is_retried():
    stop = threading.Event()
    client = _FakeClient(claim_errors=[AgentLabUnavailable("x")])

    def on_claim(n):
        if n == 2:
            stop.set()

    client.on_claim = on_claim
    _runtime(client, _FakeRegistry()).run_forever(stop)

    assert len(client.claims) == 2


def test_claim_4xx_is_fatal():
    client = _FakeClient(claim_errors=[AgentLabBadRequest("bad")])

    with pytest.raises(WorkerFatalError):
        _runtime(client, _FakeRegistry()).run_forever(threading.Event())


def test_stop_event_prevents_claim():
    stop = threading.Event()
    stop.set()
    client = _FakeClient()

    _runtime(client, _FakeRegistry()).run_forever(stop)

    assert client.claims == []


def test_heartbeat_lease_lost_does_not_abort_task():
    client = _FakeClient([_task()], beat_errors=[AgentLabLeaseLost("gone")])
    registry = _FakeRegistry(delay=0.03)

    assert _runtime(client, registry).run_once() is True
    assert client.completes[0][2] == "ok"


def test_task_timeout_becomes_error_result():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(delay=2)
    config = _config(task_timeout=1)

    assert _runtime(client, registry, config=config).run_once() is True

    _, _, status, result = client.completes[0]
    assert status == "error"
    assert "超时" in result["error"]
