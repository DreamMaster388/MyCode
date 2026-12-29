"""判分执行器：官方 harness 子进程、结果解析与失败路径。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agents.core.app_config import ConfigError
from worker.config import JudgeExecutorSettings
from worker.executors import swebench_judge
from worker.executors.swebench_judge import (
    SwebenchJudgeExecutor,
    resolve_swebench_python,
)

INSTANCE = {
    "instance_id": "demo__1",
    "repo": "demo/demo",
    "version": "1.0",
    "base_commit": "abc",
    "image": "demo:latest",
    "eval_script": "#!/bin/bash\npytest\n",
    "log_parser": "parse_log_demo",
    "eval_type": "pass_and_fail",
    "FAIL_TO_PASS": ["a"],
    "PASS_TO_PASS": ["b"],
    "model_patch": "diff --git a/x b/x\n",
}


def _executor(tmp_path, python: str | None = None) -> SwebenchJudgeExecutor:
    return SwebenchJudgeExecutor(
        config=JudgeExecutorSettings(
            swebench_python=python,
            report_dir=str(tmp_path / "judge"),
        ),
        task_timeout=30,
        swebench_python=python or "/usr/bin/python3",
    )


def _write_report(cmd, resolved=True, infra=False):
    run_id = cmd[cmd.index("--run_id") + 1]
    report_dir = Path(cmd[cmd.index("--report_dir") + 1])
    report = {
        "demo__1": {
            "patch_exists": True,
            "patch_successfully_applied": True,
            "resolved": resolved,
            "infra_failure": infra,
            "tests_status": {
                "FAIL_TO_PASS": {"success": ["a"], "failure": []},
                "PASS_TO_PASS": {"success": ["b"], "failure": []},
            },
        }
    }
    path = report_dir / "logs" / "run_evaluation" / run_id / "worker" / "demo__1" / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_empty_patch_skips_harness(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("空补丁不应启动 harness")

    monkeypatch.setattr(swebench_judge.subprocess, "run", fail)

    outcome = _executor(tmp_path).run({"instance_id": "demo__1", "model_patch": ""})

    assert outcome.status == "ok"
    assert outcome.result["resolved"] is False
    assert outcome.result["reason"] == "empty_patch"
    assert "status" not in outcome.result


def test_harness_success_parses_report(tmp_path, monkeypatch):
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        captured["report"] = _write_report(cmd)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(swebench_judge.subprocess, "run", fake_run)

    outcome = _executor(tmp_path).run(dict(INSTANCE))

    assert outcome.status == "ok"
    assert outcome.result["resolved"] is True
    assert outcome.result["tests"]["FAIL_TO_PASS"]["success"] == 1
    assert outcome.result["tests"]["PASS_TO_PASS"]["success"] == 1
    assert Path(outcome.result["report_path"]).exists()
    assert Path(outcome.result["log_path"]).exists()
    assert "status" not in outcome.result

    cmd = captured["cmd"]
    assert cmd[:3] == ["/usr/bin/python3", "-m", "swebench.harness.run_evaluation"]
    assert "--dataset_name" in cmd
    assert "--predictions_path" in cmd
    assert "--instance_ids" in cmd
    assert cmd[cmd.index("--max_workers") + 1] == "1"
    assert captured["kwargs"]["timeout"] == 30
    assert captured["kwargs"]["cwd"] == str(tmp_path / "judge")

    dataset = json.loads(Path(cmd[cmd.index("--dataset_name") + 1]).read_text())
    assert dataset[0]["instance_id"] == "demo__1"
    assert "model_patch" not in dataset[0]
    predictions = json.loads(Path(cmd[cmd.index("--predictions_path") + 1]).read_text())
    assert predictions[0]["model_patch"] == INSTANCE["model_patch"]


def test_harness_failure_without_report_is_error(tmp_path, monkeypatch):
    monkeypatch.setattr(
        swebench_judge.subprocess,
        "run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 1, "out", "boom"),
    )

    outcome = _executor(tmp_path).run(dict(INSTANCE))

    assert outcome.status == "error"
    assert "boom" in outcome.result["error"]
    assert Path(outcome.result["log_path"]).exists()


def test_infra_failure_is_error_not_unresolved(tmp_path, monkeypatch):
    def fake_run(cmd, **kwargs):
        _write_report(cmd, resolved=False, infra=True)
        return subprocess.CompletedProcess(cmd, 1, "", "infra")

    monkeypatch.setattr(swebench_judge.subprocess, "run", fake_run)

    outcome = _executor(tmp_path).run(dict(INSTANCE))

    assert outcome.status == "error"
    assert outcome.result["reason"] == "infra_failure"


def test_harness_timeout_is_error(tmp_path, monkeypatch):
    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, timeout=30)

    monkeypatch.setattr(swebench_judge.subprocess, "run", fake_run)

    outcome = _executor(tmp_path).run(dict(INSTANCE))

    assert outcome.status == "error"
    assert "超时" in outcome.result["error"]


def test_resolve_configured_python(tmp_path):
    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")

    assert resolve_swebench_python(str(python)) == str(python)


def test_resolve_env_python(tmp_path, monkeypatch):
    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")
    monkeypatch.setenv("SWEBENCH_PYTHON", str(python))

    assert resolve_swebench_python(None) == str(python)


def test_resolve_missing_python_fails(tmp_path, monkeypatch):
    monkeypatch.delenv("SWEBENCH_PYTHON", raising=False)
    monkeypatch.setattr(swebench_judge, "_CANDIDATE_PYTHONS", ())

    with pytest.raises(ConfigError, match="SWEBENCH_PYTHON|swebench"):
        resolve_swebench_python(None)


def test_register_includes_judge_when_enabled(tmp_path):
    from agents.core.app_config import ContainerSettings
    from worker.config import (
        ExecutorsSettings,
        GenerateExecutorSettings,
        JudgeExecutorSettings,
        PlatformSettings,
        WorkerConfig,
    )
    from worker.register import build_executors

    python = tmp_path / "python"
    python.write_text("", encoding="utf-8")
    worker = WorkerConfig(
        platform=PlatformSettings(base_url="http://127.0.0.1:1"),
        executors=ExecutorsSettings(
            swebench_generate=GenerateExecutorSettings(enabled=True),
            swebench_judge=JudgeExecutorSettings(
                enabled=True,
                swebench_python=str(python),
                report_dir=str(tmp_path / "judge"),
            ),
        ),
        container=ContainerSettings(),
        task_timeout=30,
    )

    registry = build_executors(worker)

    assert registry.kinds == ["swebench_generate", "swebench_judge"]
    assert registry.requires_agent_config("swebench_judge") is False
