"""会话级安全状态：preset + 读/写 grant，派生唯一策略。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from .policy import AccessPolicy

_PRESETS = {
    "plan": {"read_all": False, "write_allowed": False, "approval_allowed": True},
    "build": {"read_all": False, "write_allowed": True, "approval_allowed": True},
    "trusted": {"read_all": True, "write_allowed": True, "approval_allowed": False},
}

PRESET_NAMES = tuple(_PRESETS)


def _real(path: str) -> str:
    return os.path.realpath(path)


@dataclass
class SecurityState:
    """每个会话唯一的安全状态；页面、工具、审批都读这一份。"""

    preset: str = "build"
    read_grants: set[str] = field(default_factory=set)
    write_grants: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.set_preset(self.preset)

    def set_preset(self, preset: str) -> None:
        if preset not in _PRESETS:
            raise ValueError(f"unknown preset: {preset!r}")
        self.preset = preset

    def add_read_grant(self, path: str) -> str:
        real = _real(path)
        self.read_grants.add(real)
        return real

    def remove_read_grant(self, path: str) -> bool:
        real = _real(path)
        if real in self.read_grants:
            self.read_grants.remove(real)
            return True
        return False

    def add_write_grant(self, path: str) -> str:
        real = _real(path)
        self.write_grants.add(real)
        return real

    def remove_write_grant(self, path: str) -> bool:
        real = _real(path)
        if real in self.write_grants:
            self.write_grants.remove(real)
            return True
        return False

    def policy(self, workspace: str) -> AccessPolicy:
        preset = _PRESETS[self.preset]
        write_roots = (
            tuple(sorted(self.write_grants)) if preset["write_allowed"] else ()
        )
        return AccessPolicy(
            workspace=_real(workspace),
            read_roots=tuple(sorted(self.read_grants)),
            write_roots=write_roots,
            read_all=preset["read_all"],
            write_allowed=preset["write_allowed"],
            approval_allowed=preset["approval_allowed"],
        )
