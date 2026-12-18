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


def _load_seed(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    if not all(isinstance(item, dict) for item in items):
        raise ValueError("seed 文件必须是任务对象或任务对象数组")
    return items


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 mock AgentLab")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--seed", default=None, help="初始任务 JSON 文件")
    parser.add_argument("--results-dir", default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--lease-seconds", type=float, default=60.0)
    parser.add_argument("--claim-poll-timeout", type=float, default=30.0)
    parser.add_argument("--no-auto-chain", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    settings = MockSettings(
        results_dir=Path(args.results_dir),
        lease_seconds=args.lease_seconds,
        claim_poll_timeout=args.claim_poll_timeout,
        auto_chain=not args.no_auto_chain,
    )
    try:
        initial = _load_seed(args.seed)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[mock AgentLab] seed 加载失败: {exc}", file=sys.stderr)
        return 2
    app = create_app(settings, initial)
    print(
        f"[mock AgentLab] http://{args.host}:{args.port} "
        f"results={settings.results_dir} tasks={len(initial)}",
        flush=True,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
