"""worker 单实例 run_task：任务/结果契约与安全开关。"""

from types import SimpleNamespace

import pytest

from agents.agent.run import RunResult, RunStatus, RunUsage
from agents.core.app_config import Config, ConfigError
from eval import container_runner


class _FakeSandbox:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def ensure_image(self, pull_timeout=0):
        return SimpleNamespace(ok=True, out="", err="")

    def start(self):
        return SimpleNamespace(ok=True, out="", err="")

    def model_patch(self, exclude_paths=None):
        return SimpleNamespace(ok=True, out="diff --git a/x b/x\n", err="")

    def stop(self):
        pass


class _FakeAgent:
    def __init__(self, result: RunResult):
        self._result = result
        self.diagnostics = {
            "tool_calls": {"Read": 1},
            "bash_calls": 0,
            "test_runs": 0,
            "unknown_tools": 0,
            "tool_errors": 0,
            "edited_files": {"a.py"},
        }
        self.prompts = []

    def run(self, text):
        self.prompts.append(text)
        return self._result


def _agent_result(
    *,
    steps=3,
    input_tokens=10,
    output_tokens=2,
    cached_tokens=0,
    cache_hit_available=True,
    duration_seconds=1.0,
    context_usage=None,
    status=RunStatus.SUCCESS,
    final_text="done",
):
    usage = RunUsage()
    usage.record(
        {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cache_hit_tokens": cached_tokens,
            "cache_hit_available": cache_hit_available,
        }
    )
    return RunResult(
        final_text=final_text,
        status=status,
        steps=steps,
        duration_seconds=duration_seconds,
        usage=usage,
        context_usage=context_usage
        or {"categories": {"system": 1}, "tools": {}, "summary_calls": 0},
    )


def _config(**overrides) -> Config:
    values = {
        "trace": {"enabled": False},
        "llm": {"model": "worker-model"},
        "worker": {
            "container": {
                "network": "none",
                "pull_timeout": 123,
                "workdir": "/testbed",
            },
            "task_timeout": 60,
        },
    }
    values.update(overrides)
    return Config(**values)


def _task():
    return {
        "instance_id": "demo__1",
        "image": "demo:latest",
        "problem_statement": "fix it",
        "eval_script": "source /opt/miniconda3/bin/activate\nconda activate testbed\ncd /testbed\n",
        "test_patch": "",
        "test_files": [],
    }


def test_run_task_returns_single_instance_result(monkeypatch):
    captured = {}
    fake_agent = _FakeAgent(
        _agent_result(
            steps=3,
            input_tokens=10,
            output_tokens=2,
            cached_tokens=0,
            cache_hit_available=True,
            duration_seconds=1.0,
            context_usage={
                "categories": {"system": 1},
                "tools": {},
                "summary_calls": 0,
            },
        )
    )

    def fake_build_agent(config, sandbox):
        captured["config"] = config
        captured["sandbox"] = sandbox
        return fake_agent

    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    monkeypatch.setattr(container_runner, "build_worker_agent", fake_build_agent)

    record = container_runner.run_task(_config(), _task())

    assert record["status"] == "ok"
    assert record["instance_id"] == "demo__1"
    assert record["model_patch"] == "diff --git a/x b/x\n"
    assert record["model_name_or_path"] == "worker-model"
    assert "resolved" not in record
    assert record["steps"] == 3
    assert record["tokens"] == 12
    assert record["context_usage"]["categories"]["system"] == 1
    assert record["diagnostics"]["edited_files"] == ["a.py"]
    assert "path_guard" not in record["diagnostics"]
    assert "path_guard_denials" not in record["diagnostics"]
    assert captured["sandbox"].kwargs["network"] == "none"
    assert fake_agent.prompts == ["fix it"]


def test_worker_trace_must_be_disabled():
    with pytest.raises(ConfigError):
        container_runner.run_task(_config(trace={"enabled": True}), _task())


def test_task_without_problem_statement_fails(monkeypatch):
    monkeypatch.setattr(container_runner, "DockerSandbox", _FakeSandbox)
    task = _task()
    task.pop("problem_statement")

    record = container_runner.run_task(_config(), task)

    assert record["status"] == "error"
    assert "problem_statement" in record["error"]
