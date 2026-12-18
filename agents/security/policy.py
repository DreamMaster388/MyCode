"""唯一的安全判定：一份策略 + 一个 decide。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Literal

AccessKind = Literal["read", "write"]


class Verdict(str, Enum):
    """一次访问的判定结果。"""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class AccessPolicy:
    """一次判定所需的全部信息；由 SecurityState 按 preset + grant 派生。"""

    workspace: str
    read_roots: tuple[str, ...] = ()
    write_roots: tuple[str, ...] = ()
    read_all: bool = False
    write_allowed: bool = True
    approval_allowed: bool = True


def _real(path: str) -> str:
    return os.path.realpath(path)


def _resolve(workspace: str, path: str) -> str:
    """把调用方路径解析成真实身份；相对路径按工作区解析。"""
    if not os.path.isabs(path):
        path = os.path.join(workspace, path)
    return _real(path)


def _within(root: str, target: str) -> bool:
    """target 是否等于 root 或位于 root 之下；按路径分量比较。"""
    try:
        return os.path.commonpath([_real(root), _real(target)]) == _real(root)
    except ValueError:
        return False


def _within_any(workspace: str, roots: tuple[str, ...], target: str) -> bool:
    return _within(workspace, target) or any(_within(root, target) for root in roots)


def decide(policy: AccessPolicy, kind: AccessKind, path: str) -> Verdict:
    """读/写判定：ALLOW 直接放行，ASK 进入审批，DENY 不可审批。"""
    target = _resolve(policy.workspace, path)
    if kind == "read":
        if policy.read_all or _within_any(policy.workspace, policy.read_roots, target):
            return Verdict.ALLOW
        return Verdict.ASK if policy.approval_allowed else Verdict.DENY
    if kind == "write":
        if not policy.write_allowed:
            return Verdict.DENY
        if _within_any(policy.workspace, policy.write_roots, target):
            return Verdict.ALLOW
        return Verdict.ASK if policy.approval_allowed else Verdict.DENY
    raise ValueError(f"unknown access kind: {kind!r}")


def grant_root(path: str) -> str:
    """永久批准时写入 grant 的目录：目标是目录取自身，否则取父目录。"""
    real = _real(path)
    if os.path.isdir(real):
        return real
    parent = os.path.dirname(real)
    return parent or real
