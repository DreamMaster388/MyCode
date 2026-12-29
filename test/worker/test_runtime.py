"""worker 主循环：领取、执行、续租、提交与失败语义。"""

from __future__ import annotations

import threading
import time

import pytest

from agents.core.app_config import ContainerSettings
from agents.core.defaults import DEFAULT_SYSTEM_PROMPT
from worker.config import (
    ExecutorsSettings,
    GenerateExecutorSettings,
    JudgeExecutorSettings,
    PlatformSettings,
    WorkerConfig,
)
from worker.executors.base import ExecutionResult
from worker.protocol import (
    AgentLabBadRequest,
    AgentLabConflict,
    AgentLabInternalError,
    AgentLabLeaseLost,
    AgentLabNotFound,
    AgentLabUnavailable,
    Task,
)
from worker.runtime import WorkerFatalError, WorkerRuntime


def _config(**overrides) -> WorkerConfig:
    values = {
        "platform": PlatformSettings(
            base_url="http://127.0.0.1:1",
            worker_id="w1",
            wait_seconds=0.01,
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
    def __init__(
        self,
        tasks=(),
        claim_errors=(),
        complete_errors=(),
        beat_errors=(),
        config_responses=(),
        config_errors=(),
        config_delay=0.0,
        beat_delay=0.0,
    ):
        self.tasks = list(tasks)
        self.claim_errors = list(claim_errors)
        self.complete_errors = list(complete_errors)
        self.beat_errors = list(beat_errors)
        self.config_responses = list(config_responses)
        self.config_errors = list(config_errors)
        self.config_delay = config_delay
        self.beat_delay = beat_delay
        self.claims = []
        self.beats = []
        self.completes = []
        self.config_requests = []
        self.on_claim = None

    def claim(self, worker_id, executors, *, wait_seconds=30.0):
        self.claims.append((worker_id, list(executors), wait_seconds))
        if self.on_claim is not None:
            self.on_claim(len(self.claims))
        if self.claim_errors:
            raise self.claim_errors.pop(0)
        return self.tasks.pop(0) if self.tasks else None

    def heartbeat(self, task_id, worker_id, attempt):
        self.beats.append((task_id, worker_id, attempt))
        if self.beat_delay:
            time.sleep(self.beat_delay)
        if self.beat_errors:
            raise self.beat_errors.pop(0)
        return {"lease_seconds": 60}

    def complete(self, task_id, worker_id, attempt, status, result):
        self.completes.append((task_id, worker_id, attempt, status, result))
        if self.complete_errors:
            raise self.complete_errors.pop(0)
        return {"accepted": True, "judge_task_id": None}

    def get_agent_config(self, agent_config_id):
        self.config_requests.append(agent_config_id)
        if self.config_delay:
            time.sleep(self.config_delay)
        if self.config_errors:
            raise self.config_errors.pop(0)
        if self.config_responses:
            return self.config_responses.pop(0)
        return {"agent_config_id": agent_config_id, "config": {}}


class _FakeRegistry:
    def __init__(self, result=None, error=None, delay=0.0, requires_config=False):
        self.result = (
            result if result is not None else ExecutionResult(status="ok", result={"answer": 1})
        )
        self.error = error
        self.delay = delay
        self.requires_config = requires_config
        self.calls = []
        self.agent_configs = []

    @property
    def kinds(self):
        return ["swebench_generate"]

    def requires_agent_config(self, kind):
        if isinstance(self.requires_config, dict):
            return self.requires_config.get(kind, False)
        return self.requires_config

    def execute(self, kind, payload, agent_config=None):
        self.calls.append((kind, payload))
        self.agent_configs.append(agent_config)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.result


def _task(
    *,
    task_id="t1",
    executor="swebench_generate",
    agent_config_id="full",
    payload=None,
    attempt=1,
) -> Task:
    return Task(
        task_id=task_id,
        agent_config_id=agent_config_id,
        executor=executor,
        payload={"instance_id": "demo__1"} if payload is None else payload,
        attempt=attempt,
    )


def _config_response(agent_config_id="full", **config):
    return {"agent_config_id": agent_config_id, "config": config}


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
    assert client.beats and all(beat[2] == 1 for beat in client.beats)
    assert len(client.completes) == 1
    task_id, worker_id, attempt, status, result = client.completes[0]
    assert (task_id, worker_id, attempt, status) == ("t1", "w1", 1, "ok")
    assert result["answer"] == 1
    assert "status" not in result
    assert "agent_config_id" not in result


def test_run_once_returns_false_when_no_task():
    client = _FakeClient()

    assert _runtime(client, _FakeRegistry()).run_once() is False
    assert client.completes == []


def test_executor_exception_becomes_error_result():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(error=RuntimeError("boom"))

    assert _runtime(client, registry).run_once() is True

    _, _, _, status, result = client.completes[0]
    assert status == "error"
    assert "boom" in result["error"]
    assert result["instance_id"] == "demo__1"
    assert "status" not in result
    assert "agent_config_id" not in result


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


@pytest.mark.parametrize(
    "error",
    [
        AgentLabBadRequest("bad"),
        AgentLabNotFound("missing", status_code=404),
        AgentLabConflict("conflict", status_code=409),
    ],
)
def test_complete_4xx_is_not_retried(error):
    client = _FakeClient([_task()], complete_errors=[error])

    with pytest.raises(WorkerFatalError):
        _runtime(client, _FakeRegistry()).run_once()
    assert len(client.completes) == 1


def test_complete_500_is_not_retried():
    client = _FakeClient([_task()], complete_errors=[AgentLabInternalError("bad")])

    with pytest.raises(WorkerFatalError):
        _runtime(client, _FakeRegistry()).run_once()
    assert len(client.completes) == 1


def test_complete_lease_lost_discards_result_and_continues():
    client = _FakeClient([_task()], complete_errors=[AgentLabLeaseLost("gone")])

    assert _runtime(client, _FakeRegistry()).run_once() is True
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


@pytest.mark.parametrize(
    "beat_error",
    [AgentLabLeaseLost("gone"), AgentLabInternalError("bad")],
)
def test_heartbeat_terminal_error_finishes_without_complete(beat_error):
    client = _FakeClient([_task()], beat_errors=[beat_error])
    registry = _FakeRegistry(delay=0.03)

    assert _runtime(client, registry).run_once() is True
    assert len(registry.calls) == 1
    assert client.completes == []


def test_task_timeout_becomes_error_result():
    client = _FakeClient([_task()])
    registry = _FakeRegistry(delay=2)
    config = _config(task_timeout=1)

    assert _runtime(client, registry, config=config).run_once() is True

    _, _, _, status, result = client.completes[0]
    assert status == "error"
    assert "超时" in result["error"]
    assert result["instance_id"] == "demo__1"


def test_generate_task_builds_config_from_platform_and_defaults():
    response = _config_response(
        "cfg1",
        tools=["Bash", "Read"],
        window=32768,
        compression_threshold=0.5,
        truncation={
            "enabled": True,
            "threshold": 1000,
            "head_chars": 900,
            "tail_chars": 100,
            "unknown": 1,
        },
        summary={"enabled": True, "keep_rounds": 3},
        recall={"enabled": True},
        path_guard=False,
        kernel_sandbox=False,
        future_field=1,
    )
    task = _task(agent_config_id="cfg1")
    client = _FakeClient([task], config_responses=[response])
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    assert client.config_requests == ["cfg1"]
    config = registry.agent_configs[0]
    assert config.tools.Read.enabled is True
    assert config.tools.Bash.enabled is True
    assert config.tools.Write.enabled is False
    assert config.tools.Edit.enabled is False
    assert config.tools.Grep.enabled is False
    assert config.tools.Glob.enabled is False
    assert config.context.window == 32768
    assert config.context.compression_threshold == 0.5
    assert config.context.truncation.enabled is True
    assert config.context.truncation.threshold == 1000
    assert config.context.summary.enabled is True
    assert config.context.summary.keep_rounds == 3
    assert config.context.recall.enabled is True
    assert config.security.path_guard.enabled is True
    assert config.security.kernel_sandbox.enabled is True
    assert config.trace.enabled is False
    assert config.llm.model == "deepseek-chat"
    assert config.agent.max_steps == 25
    assert config.agent.prompt == DEFAULT_SYSTEM_PROMPT
    assert config.worker.container.pull_timeout == 10
    assert config.worker.task_timeout == 30


def test_empty_platform_config_keeps_config_defaults():
    client = _FakeClient([_task()], config_responses=[_config_response()])
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    config = registry.agent_configs[0]
    assert all(
        getattr(config.tools, name).enabled
        for name in ("Read", "Write", "Edit", "Bash", "Grep", "Glob")
    )
    assert config.context.truncation.enabled is False
    assert config.context.summary.enabled is False
    assert config.context.recall.enabled is False


def test_config_is_fetched_for_every_task_without_cache():
    tasks = [_task(task_id="t1"), _task(task_id="t2")]
    client = _FakeClient(
        tasks,
        config_responses=[_config_response(), _config_response()],
    )
    registry = _FakeRegistry(requires_config=True)
    runtime = _runtime(client, registry)

    assert runtime.run_once() is True
    assert runtime.run_once() is True

    assert client.config_requests == ["full", "full"]
    assert len(registry.calls) == 2


def test_judge_task_does_not_read_config():
    task = _task(executor="swebench_judge", agent_config_id=None)
    client = _FakeClient([task])
    registry = _FakeRegistry(
        requires_config={"swebench_generate": True, "swebench_judge": False}
    )

    assert _runtime(client, registry).run_once() is True

    assert client.config_requests == []
    assert registry.agent_configs == [None]


@pytest.mark.parametrize(
    "response",
    [
        {"agent_config_id": "other", "config": {}},
        {"agent_config_id": "full", "config": {"tools": []}},
        {"agent_config_id": "full", "config": {"tools": ["NotATool"]}},
        {"agent_config_id": "full", "config": {"window": 0}},
        {
            "agent_config_id": "full",
            "config": {"truncation": {"threshold": 100, "head_chars": 80, "tail_chars": 30}},
        },
        {"agent_config_id": "full", "config": {"summary": "yes"}},
    ],
)
def test_invalid_platform_config_completes_error(response):
    client = _FakeClient([_task()], config_responses=[response])
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    assert registry.calls == []
    _, _, _, status, result = client.completes[0]
    assert status == "error"
    assert result["instance_id"] == "demo__1"
    assert "agent 配置" in result["error"]
    assert "status" not in result
    assert "agent_config_id" not in result


@pytest.mark.parametrize(
    "error",
    [
        AgentLabNotFound("missing", status_code=404),
        AgentLabBadRequest("bad", status_code=400),
    ],
)
def test_config_lookup_rejection_completes_error(error):
    client = _FakeClient([_task()], config_errors=[error])
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    assert client.config_requests == ["full"]
    assert registry.calls == []
    _, _, _, status, result = client.completes[0]
    assert status == "error"
    assert result["instance_id"] == "demo__1"
    assert "agent 配置" in result["error"]


@pytest.mark.parametrize(
    "error",
    [AgentLabUnavailable("down"), AgentLabInternalError("server")],
)
def test_config_transient_error_retries_then_succeeds(error):
    client = _FakeClient(
        [_task()],
        config_errors=[error],
        config_responses=[_config_response()],
    )
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    assert len(client.config_requests) == 2
    assert len(registry.calls) == 1
    assert client.completes[0][3] == "ok"


def test_heartbeat_lost_during_config_fetch_abandons_task():
    client = _FakeClient(
        [_task()],
        beat_errors=[AgentLabLeaseLost("gone")],
        config_errors=[AgentLabUnavailable("down")] * 1000,
        config_delay=0.001,
        beat_delay=0.02,
    )
    registry = _FakeRegistry(requires_config=True)

    assert _runtime(client, registry).run_once() is True

    assert len(client.config_requests) >= 1
    assert registry.calls == []
    assert client.completes == []
