"""生成执行器薄适配、注册表与示例配置。"""

from __future__ import annotations

from pathlib import Path

import pytest

from agents.core.app_config import Config, ContainerSettings
from worker.config import (
    ExecutorsSettings,
    GenerateExecutorSettings,
    JudgeExecutorSettings,
    PlatformSettings,
    WorkerConfig,
    load_worker_config,
)
from worker.executors import swebench_generate
from worker.executors.safety import SafetyExecutor
from worker.executors.swebench_generate import SwebenchGenerateExecutor
from worker.register import build_executors


def _agent_config() -> Config:
    return Config(llm={"model": "demo-model"}, trace={"enabled": False})


def _worker_config() -> WorkerConfig:
    return WorkerConfig(
        platform=PlatformSettings(base_url="http://127.0.0.1:1"),
        executors=ExecutorsSettings(
            swebench_generate=GenerateExecutorSettings(enabled=True),
            swebench_judge=JudgeExecutorSettings(enabled=False),
        ),
        container=ContainerSettings(),
        task_timeout=30,
    )


def test_generate_executor_delegates_to_run_task(monkeypatch):
    captured = {}

    def fake_run_task(config, payload):
        captured["config"] = config
        captured["payload"] = payload
        return {"status": "ok", "model_patch": "diff --git a/x b/x\n", "steps": 3}

    monkeypatch.setattr(swebench_generate, "run_task", fake_run_task)
    executor = SwebenchGenerateExecutor()
    executor_config = _agent_config()

    outcome = executor.run(
        {"instance_id": "demo__1", "image": "demo:latest"},
        executor_config,
    )

    assert outcome.status == "ok"
    assert outcome.result["model_patch"].startswith("diff --git")
    assert "status" not in outcome.result
    assert captured["config"].llm.model == "demo-model"
    assert captured["payload"] == {"instance_id": "demo__1", "image": "demo:latest"}


def test_generate_executor_returns_error_record(monkeypatch):
    monkeypatch.setattr(
        swebench_generate,
        "run_task",
        lambda config, payload: {"status": "error", "error": "image unavailable"},
    )

    outcome = SwebenchGenerateExecutor().run({"instance_id": "x"}, _agent_config())

    assert outcome.status == "error"
    assert outcome.result == {"error": "image unavailable"}


def test_generate_executor_rejects_unknown_status(monkeypatch):
    monkeypatch.setattr(
        swebench_generate,
        "run_task",
        lambda config, payload: {"status": "weird", "answer": 1},
    )

    with pytest.raises(ValueError, match="status"):
        SwebenchGenerateExecutor().run({"instance_id": "x"}, _agent_config())


def test_registry_only_contains_enabled_generate():
    registry = build_executors(_worker_config())

    assert registry.kinds == ["swebench_generate"]
    assert "safety" not in registry.kinds
    assert registry.requires_agent_config("swebench_generate") is True


def test_registry_rejects_missing_agent_config():
    registry = build_executors(_worker_config())

    with pytest.raises(ValueError, match="agent 配置"):
        registry.execute("swebench_generate", {"instance_id": "x"})


def test_safety_is_placeholder_not_registered():
    assert SafetyExecutor.kind == "safety"
    assert "safety" not in build_executors(_worker_config()).kinds


def test_example_worker_config_loads():
    config = load_worker_config(Path("configs/worker.yaml"))

    assert config.platform.base_url == "http://127.0.0.1:8765"
    assert config.executors.swebench_generate.enabled is True
    assert config.executors.swebench_judge.enabled is True
    assert config.container.workdir == "/testbed"
