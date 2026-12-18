"""沙箱后端抽象。

这一层只回答"如何把任意 argv 关进内核围栏", 不做策略判定。调用方通过
`SandboxProvider` 拿到具体后端, 把任意 argv 包装成受限 argv 后交给
`subprocess` 执行。
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class SandboxUnavailableError(RuntimeError):
    """没有任何可用后端(或用户强制的后端不可用)。

    调用方必须 fail-closed: 拒绝执行外部命令, 而不是退回无围栏执行。
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)


# 被内核围栏拒绝时, 命令自身通常会把这些字样写到 stderr (EACCES/EROFS/EPERM)。
# 注意: 这只是"方言匹配", 正常权限错误也可能命中 —— 作为启发式使用。
_DEFAULT_DENIAL_SIGNATURES: tuple[str, ...] = (
    "read-only file system",
    "permission denied",
    "operation not permitted",
)


@dataclass(frozen=True)
class SandboxRoots:
    """一次执行允许读写的根；由调用方从当前策略计算后传入。"""

    read_roots: tuple[str, ...] = ()
    write_roots: tuple[str, ...] = ()
    read_all: bool = False


@dataclass(frozen=True)
class ConfinedCommand:
    """平台后端包装后的可执行命令。

    argv               : 直接交给 subprocess 的完整参数列表。
    backend            : 后端名 ('bwrap' / 'landlock' / 'none')。
    denial_signatures  : 出事时用于判定"这是策略拒绝而非命令报错"的 stderr 子串。
    enforcement        : 'full' 完全受限; 'partial' 仅部分维度受限(如无网络隔离)。
    """

    argv: tuple[str, ...]
    backend: str
    denial_signatures: tuple[str, ...] = field(default=_DEFAULT_DENIAL_SIGNATURES)
    enforcement: str = "full"
    env_overrides: dict[str, str] = field(default_factory=dict)

    def looks_like_denial(self, returncode: int, stderr: str | None) -> bool:
        """非零退出且 stderr 命中方言 -> 认为是内核围栏拒绝。"""
        if returncode == 0 or not self.denial_signatures:
            return False
        low = (stderr or "").lower()
        return any(sig in low for sig in self.denial_signatures)


@runtime_checkable
class SandboxBackend(Protocol):
    """一个沙箱后端。"""

    name: str

    def available(self) -> bool:
        """本机是否可用(探测一次, 实现内部应缓存)。"""
        ...

    def confine(self, argv: Sequence[str], roots: SandboxRoots) -> ConfinedCommand:
        """把任意 argv 包装成受限命令。不可用时应抛 SandboxUnavailableError。"""
        ...


def _existing_roots(candidates: Sequence[str], *, dirs_only: bool) -> list[str]:
    """realpath 归一、去重、只保留已存在路径。"""
    seen: set[str] = set()
    roots: list[str] = []
    for raw in candidates:
        real = os.path.realpath(raw)
        if real in seen or not os.path.exists(real):
            continue
        if dirs_only and not os.path.isdir(real):
            continue
        seen.add(real)
        roots.append(real)
    return roots


def system_read_roots() -> list[str]:
    """命令能启动所需的最小系统读根（含当前解释器前缀）。"""
    return _existing_roots(SYSTEM_READ_ROOTS, dirs_only=False)


def read_roots_for(roots: SandboxRoots) -> list[str]:
    """一次执行允许读取的根。

    read_all 时返回根目录 "/"（全盘可读）; 否则是系统最小集 + 调用方给的
    可读根。读根可以是文件（如 /etc/passwd），启动器对文件只授予 read_file。
    """
    if roots.read_all:
        return ["/"]
    return _existing_roots([*SYSTEM_READ_ROOTS, *roots.read_roots], dirs_only=False)


def write_roots_for(roots: SandboxRoots) -> list[str]:
    """一次执行允许写入的根。

    没有写根表示只读（不额外放行 /tmp）; 有写根时补上 /tmp 与系统临时目录，
    否则命令无法创建临时文件。
    """
    if not roots.write_roots:
        return []
    return _existing_roots([*roots.write_roots, "/tmp", tempfile.gettempdir()], dirs_only=True)


# 系统命令运行所需的最小可读根。
# 除固定系统目录外, 还需包含当前解释器前缀(conda/venv): 否则围栏内
# `python -c pass` 连标准库都读不到。逐项用途见下面的列表。
def _interpreter_read_roots() -> tuple[str, ...]:
    """当前解释器/工具链的读根(随运行环境变化, 只保留真实存在的目录)。"""
    candidates = (
        getattr(sys, "base_prefix", ""),
        getattr(sys, "prefix", ""),
        os.path.dirname(os.path.realpath(sys.executable)),
    )
    roots: list[str] = []
    for raw in candidates:
        if not raw or raw in roots:
            continue
        if os.path.isdir(os.path.realpath(raw)):
            roots.append(raw)
    return tuple(roots)


SYSTEM_READ_ROOTS: tuple[str, ...] = (
    # 二进制、共享库、zoneinfo、/usr/lib/ssl 等默认数据目录。
    "/usr",
    # 非合并 /usr 的系统上这些是独立目录; 合并 /usr 时 realpath 会去重。
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    # 设备节点: git 会打开 /dev/null, 其它命令可能用 /dev/urandom 等。
    "/dev",
    # SSL CA 证书。
    "/etc/ssl",
    # 动态链接缓存、系统时区(部分发行版 /etc/localtime 是普通文件)。
    "/etc/ld.so.cache",
    "/etc/localtime",
    # 用户/组解析; 只放行必要文件, 不放行整个 /etc。
    "/etc/passwd",
    "/etc/group",
    "/etc/nsswitch.conf",
    # 主机名与 DNS 解析文件(网络限制不在本期, 这里只保证命令可读)。
    "/etc/hosts",
    "/etc/resolv.conf",
    # 系统级 git 配置(不存在时由 read_roots 过滤掉)。
    "/etc/gitconfig",
) + _interpreter_read_roots()
