"""启动 mock AgentLab：python -m worker.mock_agent_lab --seed task.json"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import uvicorn

from .app import create_app
from .store import MockSettings

DEFAULT_PORT = 8765
DEFAULT_RESULTS_DIR = "memory/worker/mock-results"


def _load_seed(path: str | None) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    if not path:
        return {}, []
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("seed 文件必须是包含 agent_configs 与 tasks 的对象")
    raw_configs = data.get("agent_configs")
    raw_tasks = data.get("tasks")
    if not isinstance(raw_configs, dict):
        raise ValueError("seed.agent_configs 必须是对象")
    if not isinstance(raw_tasks, list) or not all(isinstance(item, dict) for item in raw_tasks):
        raise ValueError("seed.tasks 必须是任务对象数组")
    configs: dict[str, dict[str, Any]] = {}
    for config_id, config in raw_configs.items():
        if not isinstance(config_id, str) or not config_id.strip():
            raise ValueError("seed.agent_configs 的编号必须是非空字符串")
        if not isinstance(config, dict):
            raise ValueError(f"seed.agent_configs.{config_id} 必须是对象")
        configs[config_id] = config
    return configs, raw_tasks


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 mock AgentLab")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--seed", default=None, help="初始任务 JSON 文件")
    parser.add_argument("--results-dir", default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--lease-seconds", type=float, default=60.0)
    parser.add_argument("--no-auto-chain", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    settings = MockSettings(
        results_dir=Path(args.results_dir),
        lease_seconds=args.lease_seconds,
        auto_chain=not args.no_auto_chain,
    )
    try:
        initial_configs, initial_tasks = _load_seed(args.seed)
        app = create_app(settings, initial_tasks, initial_configs)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[mock AgentLab] seed 加载失败: {exc}", file=sys.stderr)
        return 2
    print(
        f"[mock AgentLab] http://{args.host}:{args.port} "
        f"results={settings.results_dir} tasks={len(initial_tasks)}",
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
