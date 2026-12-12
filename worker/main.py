"""worker 启动入口：python -m worker.main --config ... --agent-config ..."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from typing import Sequence

from .client import AgentLabClient
from .config import (
    WorkerConfig,
    effective_agent_config,
    load_agent_config,
    load_worker_config,
)
from .register import build_executors
from .runtime import WorkerFatalError, WorkerRuntime

logger = logging.getLogger("worker.main")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 AgentLab worker")
    parser.add_argument("--config", required=True, help="worker 本地配置 YAML")
    parser.add_argument("--agent-config", required=True, help="agent 配置 YAML")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        worker_config = load_worker_config(args.config)
        agent_config = effective_agent_config(
            load_agent_config(args.agent_config),
            worker_config,
        )
        registry = build_executors(worker_config, agent_config)
    except Exception as exc:  # ConfigError 及其包装
        print(f"[worker] 启动失败: {exc}", file=sys.stderr)
        return 2

    client = AgentLabClient(
        worker_config.platform.base_url,
        request_timeout=worker_config.platform.request_timeout,
        claim_poll_timeout=worker_config.platform.claim_poll_timeout,
    )
    runtime = WorkerRuntime(client, registry, worker_config)

    stop = threading.Event()

    def _stop(signum, _frame):
        logger.info("收到信号 %s，停止领取新任务", signum)
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    logger.info(
        "worker 启动: id=%s platform=%s executors=%s",
        worker_config.platform.worker_id,
        worker_config.platform.base_url,
        ",".join(registry.kinds),
    )
    try:
        runtime.run_forever(stop)
    except WorkerFatalError as exc:
        logger.error("worker 终止: %s", exc)
        return 1
    except KeyboardInterrupt:
        logger.info("收到中断，退出")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
