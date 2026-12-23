"""SWE-bench 判分执行器：离线单实例数据集 + 官方 harness。"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any, Literal

from agents.core.app_config import Config, ConfigError

from ..config import JudgeExecutorSettings
from .base import ExecutionResult, Executor

_CANDIDATE_PYTHONS = (
    Path.home() / "anaconda3/envs/swebench/bin/python",
    Path.home() / "miniconda3/envs/swebench/bin/python",
    Path("/opt/conda/envs/swebench/bin/python"),
)

MODEL_NAME = "worker"


def _outcome(status: Literal["ok", "error"], **result: Any) -> ExecutionResult:
    return ExecutionResult(status=status, result=result)


def resolve_swebench_python(configured: str | None) -> str:
    """按配置、环境变量、conda 环境的顺序找 harness 解释器。"""
    if configured:
        return _existing_python(configured, "worker 配置")
    env_python = os.environ.get("SWEBENCH_PYTHON")
    if env_python:
        return _existing_python(env_python, "SWEBENCH_PYTHON")
    for candidate in _CANDIDATE_PYTHONS:
        if candidate.is_file():
            return str(candidate)
    raise ConfigError(
        "找不到 swebench 解释器：请在 worker 配置里设置 "
        "executors.swebench_judge.swebench_python，或设置 SWEBENCH_PYTHON"
    )


def _existing_python(path: str, source: str) -> str:
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        raise ConfigError(f"{source} 指向的 swebench 解释器不存在: {candidate}")
    return str(candidate)


class SwebenchJudgeExecutor(Executor):
    kind = "swebench_judge"

    def __init__(
        self,
        *,
        config: JudgeExecutorSettings,
        task_timeout: int,
        swebench_python: str,
    ) -> None:
        self._config = config
        self._task_timeout = task_timeout
        self._swebench_python = swebench_python

    def run(
        self,
        payload: dict[str, Any],
        agent_config: Config | None = None,
    ) -> ExecutionResult:
        instance = {key: value for key, value in payload.items() if key != "model_patch"}
        instance_id = str(instance.get("instance_id") or "")
        if not instance_id:
            return _outcome("error", error="判分任务缺少 instance_id")

        patch = str(payload.get("model_patch") or "")
        if not patch.strip():
            return _outcome(
                "ok",
                resolved=False,
                reason="empty_patch",
                instance_id=instance_id,
            )

        report_dir = Path(self._config.report_dir).expanduser().resolve()
        report_dir.mkdir(parents=True, exist_ok=True)
        run_id = f"worker-{uuid.uuid4().hex[:10]}"
        dataset_path = report_dir / f"{run_id}.dataset.json"
        predictions_path = report_dir / f"{run_id}.predictions.json"
        dataset_path.write_text(json.dumps([instance], ensure_ascii=False), encoding="utf-8")
        predictions_path.write_text(
            json.dumps(
                [
                    {
                        "instance_id": instance_id,
                        "model_name_or_path": MODEL_NAME,
                        "model_patch": patch,
                    }
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cmd = [
            self._swebench_python,
            "-m",
            "swebench.harness.run_evaluation",
            "--dataset_name",
            str(dataset_path),
            "--split",
            "test",
            "--instance_ids",
            instance_id,
            "--predictions_path",
            str(predictions_path),
            "--max_workers",
            "1",
            "--timeout",
            str(self._task_timeout),
            "--run_id",
            run_id,
            "--report_dir",
            str(report_dir),
        ]
        log_path = report_dir / f"{run_id}.log"
        try:
            completed = subprocess.run(
                cmd,
                cwd=str(report_dir),
                capture_output=True,
                text=True,
                timeout=self._task_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            _write_log(log_path, cmd, exc.stdout, exc.stderr)
            return _outcome(
                "error",
                error=f"harness 超时（{self._task_timeout}s）",
                instance_id=instance_id,
                log_path=str(log_path),
            )
        except OSError as exc:
            _write_log(log_path, cmd, "", str(exc))
            return _outcome(
                "error",
                error=f"harness 启动失败: {exc}",
                instance_id=instance_id,
                log_path=str(log_path),
            )

        _write_log(log_path, cmd, completed.stdout, completed.stderr)
        report_path = self._find_report(report_dir, run_id, instance_id)
        if report_path is None:
            tail = (completed.stderr or completed.stdout or "").strip()[-800:]
            return _outcome(
                "error",
                error=f"harness 未产出报告（exit {completed.returncode}）: {tail}",
                instance_id=instance_id,
                log_path=str(log_path),
            )

        return self._parse_report(
            report_path,
            instance_id,
            log_path,
        )

    # ------------------------------------------------------------- internals --

    @staticmethod
    def _find_report(report_dir: Path, run_id: str, instance_id: str) -> Path | None:
        per_instance = (
            report_dir
            / "logs"
            / "run_evaluation"
            / run_id
            / MODEL_NAME
            / instance_id
            / "report.json"
        )
        if per_instance.is_file():
            return per_instance
        summary = report_dir / f"{MODEL_NAME}.{run_id}.json"
        if summary.is_file():
            return summary
        return None

    def _parse_report(
        self,
        report_path: Path,
        instance_id: str,
        log_path: Path,
    ) -> ExecutionResult:
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return _outcome(
                "error",
                error=f"报告不可解析: {exc}",
                instance_id=instance_id,
                report_path=str(report_path),
                log_path=str(log_path),
            )

        if instance_id in data and isinstance(data[instance_id], dict):
            report = data[instance_id]
            if report.get("infra_failure"):
                return _outcome(
                    "error",
                    reason="infra_failure",
                    resolved=False,
                    instance_id=instance_id,
                    report_path=str(report_path),
                    log_path=str(log_path),
                )
            return _outcome(
                "ok",
                resolved=bool(report.get("resolved")),
                instance_id=instance_id,
                patch_applied=bool(report.get("patch_successfully_applied")),
                tests=_tests_summary(report.get("tests_status") or {}),
                report_path=str(report_path),
                log_path=str(log_path),
            )

        resolved_ids = set(data.get("resolved_ids") or [])
        error_ids = set(data.get("error_ids") or [])
        infra_ids = set(data.get("infra_failure_ids") or [])
        if instance_id in error_ids or instance_id in infra_ids:
            return _outcome(
                "error",
                reason="infra_failure" if instance_id in infra_ids else "harness_error",
                resolved=False,
                instance_id=instance_id,
                report_path=str(report_path),
                log_path=str(log_path),
            )
        return _outcome(
            "ok",
            resolved=instance_id in resolved_ids,
            instance_id=instance_id,
            report_path=str(report_path),
            log_path=str(log_path),
        )


def _tests_summary(tests_status: dict[str, Any]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for key in ("FAIL_TO_PASS", "PASS_TO_PASS"):
        entry = tests_status.get(key) or {}
        summary[key] = {
            "success": len(entry.get("success") or []),
            "failure": len(entry.get("failure") or []),
        }
    return summary


def _write_log(
    path: Path,
    cmd: list[str],
    stdout: Any,
    stderr: Any,
) -> None:
    def _text(value: Any) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return "" if value is None else str(value)

    path.write_text(
        "cmd: "
        + " ".join(cmd)
        + "\n\nstdout:\n"
        + _text(stdout)
        + "\n\nstderr:\n"
        + _text(stderr)
        + "\n",
        encoding="utf-8",
    )


__all__ = ["SwebenchJudgeExecutor", "resolve_swebench_python"]
