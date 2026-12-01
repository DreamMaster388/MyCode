"""服务绑定配置：只监听回环地址，端口按命令行 > 环境变量 > 默认值解析。"""
from __future__ import annotations

import socket
from typing import Mapping, Optional

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
PORT_ENV_VAR = "MYCODE_WEB_PORT"

_SSH_HINT = (
    "在浏览器所在的机器上执行:\n"
    "  ssh -N -L {port}:{host}:{port} <用户名>@<运行本服务的机器>\n"
    "然后浏览器打开 http://{host}:{port}"
)


class ConfigError(ValueError):
    """启动配置非法：直接退出，不做静默回退。"""


class PortUnavailable(RuntimeError):
    """端口已被占用：直接退出，不自动顺延。"""


def resolve_port(cli_port: Optional[str], env: Mapping[str, str]) -> int:
    """解析监听端口：命令行参数优先，其次环境变量，最后默认 8000。

    非整数与超出 1-65535 的取值一律报错，避免悄悄换端口让人连错隧道。
    """
    raw = cli_port if cli_port is not None and str(cli_port).strip() else env.get(PORT_ENV_VAR)
    if raw is None or not str(raw).strip():
        return DEFAULT_PORT
    try:
        port = int(str(raw).strip())
    except (TypeError, ValueError):
        raise ConfigError(f"端口必须是整数，当前取值: {raw!r}")
    if not 1 <= port <= 65535:
        raise ConfigError(f"端口必须在 1-65535 之间，当前取值: {port}")
    return port


def ensure_port_free(port: int, host: str = HOST) -> None:
    """端口被占用时抛 PortUnavailable，让启动失败并说清原因。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        raise PortUnavailable(f"端口 {port} 无法在 {host} 上监听: {exc}") from exc
    finally:
        sock.close()


def ssh_tunnel_hint(port: int, host: str = HOST) -> str:
    """启动时打印的隧道命令示例，便于远程浏览器访问回环服务。"""
    return _SSH_HINT.format(port=port, host=host)
