"""worker 配置与 agent 配置的分层加载。"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agents.core.app_config import ConfigError
from worker.config import (
    WorkerConfig,
    effective_agent_config,
    load_agent_config,
    load_worker_config,
)


def _worker_yaml(tmp_path: Path, **overrides) -> Path:
    data = {
        "platform": {
            "base_url": "http://127.0.0.1:8765",
            "worker_id": "w1",
            "claim_poll_timeout": 2,
            "heartbeat_interval": 3,
        },
        "executors": {
            "swebench_generate": {"enabled": True},
            "swebench_judge": {"enabled": False},
        },
        "container": {"network": "none", "pull_timeout": 10, "workdir": "/testbed"},
        "task_timeout": 60,
    }
    data.update(overrides)
    path = tmp_path / "worker.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _agent_yaml(tmp_path: Path, text: str | None = None) -> Path:
    path = tmp_path / "agent.yaml"
    path.write_text(
        text
        or "llm:\n  model: demo-model\ntrace:\n  enabled: false\nworker:\n  task_timeout: 1\n",
        encoding="utf-8",
    )
    return path


def test_load_worker_and_agent_config(tmp_path):
    worker = load_worker_config(_worker_yaml(tmp_path))
    agent = load_agent_config(_agent_yaml(tmp_path))

    assert worker.platform.base_url == "http://127.0.0.1:8765"
    assert worker.platform.worker_id == "w1"
    assert worker.platform.claim_poll_timeout == 2
    assert worker.platform.heartbeat_interval == 3
    assert worker.executors.swebench_generate.enabled is True
    assert worker.executors.swebench_judge.enabled is False
    assert worker.executors.safety.enabled is False
    assert worker.task_timeout == 60
    assert agent.trace.enabled is False


def test_effective_agent_config_overrides_worker_section(tmp_path):
    worker = load_worker_config(_worker_yaml(tmp_path))
    agent = load_agent_config(_agent_yaml(tmp_path))

    effective = effective_agent_config(agent, worker)

    assert effective.worker.container.network == "none"
    assert effective.worker.container.pull_timeout == 10
    assert effective.worker.task_timeout == 60
    assert effective.llm.model == "demo-model"


def test_worker_id_defaults_to_host_and_pid(tmp_path, monkeypatch):
    path = _worker_yaml(
        tmp_path,
        platform={"base_url": "http://127.0.0.1:8765"},
    )
    monkeypatch.setattr("worker.config.socket.gethostname", lambda: "host")
    monkeypatch.setattr("worker.config.os.getpid", lambda: 42)

    worker = load_worker_config(path)

    assert worker.platform.worker_id == "host-42"


def test_missing_worker_file_fails(tmp_path):
    with pytest.raises(ConfigError, match="不存在"):
        load_worker_config(tmp_path / "missing.yaml")


def test_unknown_worker_field_fails(tmp_path):
    path = _worker_yaml(tmp_path)
    data = yaml.safe_load(path.read_text())
    data["unknown"] = 1
    path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(ConfigError, match="unknown"):
        load_worker_config(path)


def test_trace_enabled_agent_config_rejected(tmp_path):
    path = _agent_yaml(tmp_path, "llm:\n  model: demo\ntrace:\n  enabled: true\n")

    with pytest.raises(ConfigError, match="trace"):
        load_agent_config(path)


def test_no_executor_enabled_rejected(tmp_path):
    path = _worker_yaml(
        tmp_path,
        executors={
            "swebench_generate": {"enabled": False},
            "swebench_judge": {"enabled": False},
        },
    )

    with pytest.raises(ConfigError, match="执行器"):
        load_worker_config(path)


def test_safety_executor_cannot_be_enabled(tmp_path):
    path = _worker_yaml(
        tmp_path,
        executors={
            "swebench_generate": {"enabled": True},
            "swebench_judge": {"enabled": False},
            "safety": {"enabled": True},
        },
    )

    with pytest.raises(ConfigError, match="safety"):
        load_worker_config(path)


def test_worker_config_is_frozen(tmp_path):
    worker = load_worker_config(_worker_yaml(tmp_path))

    with pytest.raises(Exception):
        worker.task_timeout = 1  # type: ignore[misc]


def test_reload_returns_equivalent_settings(tmp_path):
    a = load_worker_config(_worker_yaml(tmp_path))
    b = load_worker_config(_worker_yaml(tmp_path))

    assert isinstance(a, WorkerConfig)
    assert a == b
