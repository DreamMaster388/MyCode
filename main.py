"""主入口：启动 Web 服务（浏览器为唯一交互入口）。

用法：
    python main.py                 # 读取仓库根 config.yaml，默认 http://127.0.0.1:8000
    python main.py --port 9000     # 命令行覆盖配置端口
    python -m agents               # 等价

首次使用：cp .env.example .env 并填入 LLM_API_KEY 等。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

import uvicorn

from agents.core.app_config import ConfigError as AppConfigError
from agents.core.app_config import load_config
from agents.web.app import create_app
from agents.web.config import (
    ConfigError,
    PortUnavailable,
    ensure_port_free,
    resolve_port,
    ssh_tunnel_hint,
)
from agents.web.session import BindConfig, WebSession
from agents.web.silence import silence_process_output

CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 MyCode 编码助手的 Web 界面")
    parser.add_argument("--port", default=None,
                        help="监听端口；缺省取 config.yaml 的 web.port，再缺省 8000")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(CONFIG_PATH, role="web")
    except AppConfigError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    try:
        port = resolve_port(args.port, config.web.port)
    except ConfigError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    host = config.web.host
    session = WebSession(
        os.getcwd(),
        BindConfig(host=host, port=port),
        config=config,
    )
    app = create_app(session)

    try:
        ensure_port_free(port, host)
    except PortUnavailable as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1

    print("=== 编码助手 Web 已启动 ===")
    print(f"启动目录: {session.startup_dir}")
    print(f"监听地址: http://{host}:{port}")
    print(ssh_tunnel_hint(port, host))
    print("退出: Ctrl+C（浏览器是唯一交互入口）", flush=True)
    silence_process_output()

    try:
        try:
            uvicorn.run(app, host=host, port=port, log_config=None,
                        log_level="critical", access_log=False,
                        timeout_graceful_shutdown=3)
        except SystemExit as exc:
            # uvicorn 日志被关掉了，启动期异常在这里补一条可读提示。
            code = exc.code if isinstance(exc.code, int) else 1
            if code:
                print(f"[错误] 服务异常退出（退出码 {code}），请检查端口与依赖",
                      file=sys.stderr)
            return code
    finally:
        session.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
