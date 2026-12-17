"""一条真实 SWE-bench Lite 实例的生成→判分验收。

用法：
    python -m worker.mock_agent_lab.acceptance
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import yaml
from dotenv import load_dotenv

from ..executors.swebench_judge import resolve_swebench_python

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = (
    Path(__file__).with_name("fixtures") / "swebench-lite-astropy-12907.json"
)
DEFAULT_AGENT_CONFIG = REPO_ROOT / "configs" / "arms" / "full.yaml"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_port(port: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _records(results_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not results_dir.is_dir():
        return items
    for path in results_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("executor"):
            items.append(data)
    return items


def _pick(records: list[dict[str, Any]], executor: str) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for item in records:
        if item.get("executor") != executor:
            continue
        if best is None or str(item.get("completed_at", "")) > str(
            best.get("completed_at", "")
        ):
            best = item
    return best


def _agent_config_with_env(path: Path, results_dir: Path) -> Path:
    """用 .env 的 provider 覆盖 agent 配置的 llm 段，API key 仍走环境变量。"""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    llm = data.setdefault("llm", {})
    model = os.environ.get("LLM_MODEL_ID")
    base_url = os.environ.get("LLM_BASE_URL")
    if model:
        llm["model"] = model
    if base_url:
        llm["base_url"] = base_url
    target = results_dir / "agent.yaml"
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


def _worker_yaml(
    results_dir: Path,
    port: int,
    swebench_python: str,
) -> str:
    config = {
        "platform": {
            "base_url": f"http://127.0.0.1:{port}",
            "worker_id": "acceptance",
            "request_timeout": 40,
            "claim_poll_timeout": 5,
            "poll_interval": 1,
            "heartbeat_interval": 10,
        },
        "executors": {
            "swebench_generate": {"enabled": True},
            "swebench_judge": {
                "enabled": True,
                "swebench_python": swebench_python,
                "report_dir": str(results_dir / "judge"),
            },
            "safety": {"enabled": False},
        },
        "container": {
            "network": "none",
            "pull_timeout": 7200,
            "workdir": "/testbed",
        },
        "task_timeout": 3600,
    }
    return yaml.safe_dump(config, sort_keys=False, allow_unicode=True)


def _stop(proc: subprocess.Popen | None, *, interrupt: bool = False) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.SIGINT if interrupt else signal.SIGTERM)
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def _validate(
    generate: dict[str, Any] | None,
    judge: dict[str, Any] | None,
    agent_config_id: str,
) -> list[str]:
    errors: list[str] = []
    if generate is None:
        return ["没有生成结果"]
    if judge is None:
        return ["没有判分结果"]
    if generate.get("agent_config_id") != agent_config_id:
        errors.append("生成结果的 agent_config_id 不匹配")
    if judge.get("agent_config_id") != agent_config_id:
        errors.append("判分结果的 agent_config_id 不匹配")
    if generate.get("status") != "ok":
        errors.append(f"生成任务状态为 {generate.get('status')}")
    result = generate.get("result") or {}
    if not str(result.get("model_patch") or "").strip():
        errors.append("生成补丁为空")
    if int(generate.get("heartbeat_count") or 0) < 1:
        errors.append("没有收到心跳")
    if not generate.get("judge_task_id"):
        errors.append("没有自动入队判分任务")

    judge_result = judge.get("result") or {}
    if judge.get("status") != "ok":
        errors.append(f"判分任务状态为 {judge.get('status')}")
    if not isinstance(judge_result.get("resolved"), bool):
        errors.append("判分结果缺少布尔 resolved")
    report_path = judge_result.get("report_path")
    if not report_path or not Path(report_path).is_file():
        errors.append(f"官方报告不存在: {report_path}")
    log_path = judge_result.get("log_path")
    if not log_path or not Path(log_path).is_file():
        errors.append(f"harness 日志不存在: {log_path}")
    return errors


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="跑一条 SWE-bench 实例的完整 worker 链路")
    parser.add_argument("--instance", default=str(DEFAULT_FIXTURE))
    parser.add_argument("--agent-config", default=str(DEFAULT_AGENT_CONFIG))
    parser.add_argument("--agent-config-id", default="full")
    parser.add_argument("--swebench-python", default=None)
    parser.add_argument("--results-dir", default=None)
    parser.add_argument("--timeout", type=float, default=5400)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    load_dotenv(REPO_ROOT / ".env")
    instance_path = Path(args.instance).expanduser().resolve()
    agent_config = Path(args.agent_config).expanduser().resolve()
    if not instance_path.is_file():
        print(f"[验收] 实例不存在: {instance_path}", file=sys.stderr)
        return 2
    if not agent_config.is_file():
        print(f"[验收] agent 配置不存在: {agent_config}", file=sys.stderr)
        return 2
    try:
        swebench_python = resolve_swebench_python(args.swebench_python)
    except Exception as exc:  # ConfigError
        print(f"[验收] {exc}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results_dir = (
        Path(args.results_dir or f"memory/worker/acceptance-{stamp}")
        .expanduser()
        .resolve()
    )
    results_dir.mkdir(parents=True, exist_ok=True)
    seed_path = results_dir / "seed.json"
    seed_path.write_text(
        json.dumps(
            {
                "agent_config_id": args.agent_config_id,
                "executor": "swebench_generate",
                "payload": json.loads(instance_path.read_text(encoding="utf-8")),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    agent_config = _agent_config_with_env(agent_config, results_dir)
    worker_yaml = results_dir / "worker.yaml"
    port = _free_port()
    worker_yaml.write_text(
        _worker_yaml(results_dir, port, swebench_python),
        encoding="utf-8",
    )

    mock_log = (results_dir / "mock.log").open("w", encoding="utf-8")
    worker_log = (results_dir / "worker.log").open("w", encoding="utf-8")
    mock: subprocess.Popen | None = None
    worker: subprocess.Popen | None = None
    try:
        mock = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "worker.mock_agent_lab",
                "--port",
                str(port),
                "--seed",
                str(seed_path),
                "--results-dir",
                str(results_dir / "mock"),
                "--lease-seconds",
                "90",
                "--claim-poll-timeout",
                "5",
            ],
            cwd=REPO_ROOT,
            stdout=mock_log,
            stderr=subprocess.STDOUT,
        )
        if not _wait_port(port, 15):
            print("[验收] mock 平台没有启动", file=sys.stderr)
            return 1
        print(f"[验收] agent 配置: {agent_config}", flush=True)
        worker = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "worker.main",
                "--config",
                str(worker_yaml),
                "--agent-config",
                str(agent_config),
                "--log-level",
                "INFO",
            ],
            cwd=REPO_ROOT,
            stdout=worker_log,
            stderr=subprocess.STDOUT,
        )

        deadline = time.monotonic() + args.timeout
        records: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            records = _records(results_dir / "mock")
            generate = _pick(records, "swebench_generate")
            judge = _pick(records, "swebench_judge")
            if generate is not None and judge is not None:
                break
            if worker.poll() is not None:
                print(
                    f"[验收] worker 提前退出（exit {worker.returncode}），见 {results_dir / 'worker.log'}",
                    file=sys.stderr,
                )
                return 1
            time.sleep(2)
        else:
            print(f"[验收] 超时（{args.timeout}s）", file=sys.stderr)
            return 1

        records = _records(results_dir / "mock")
        generate = _pick(records, "swebench_generate")
        judge = _pick(records, "swebench_judge")
        errors = _validate(generate, judge, args.agent_config_id)
        summary = {
            "results_dir": str(results_dir),
            "generate": generate,
            "judge": judge,
        }
        (results_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if errors:
            print("[验收] 失败:", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
            return 1
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "results_dir": str(results_dir),
                    "patch_bytes": len(
                        str((generate or {}).get("result", {}).get("model_patch", "")).encode()
                    ),
                    "heartbeats": (generate or {}).get("heartbeat_count"),
                    "resolved": (judge or {}).get("result", {}).get("resolved"),
                    "report_path": (judge or {}).get("result", {}).get("report_path"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        _stop(worker, interrupt=True)
        _stop(mock)
        worker_log.close()
        mock_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
