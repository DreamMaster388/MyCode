"""安全模型：安全状态、策略与唯一判定。"""

from __future__ import annotations

from .policy import AccessKind, AccessPolicy, Verdict, decide, grant_root
from .state import PRESET_NAMES, SecurityState

__all__ = [
    "AccessKind",
    "AccessPolicy",
    "Verdict",
    "decide",
    "grant_root",
    "SecurityState",
    "PRESET_NAMES",
]
