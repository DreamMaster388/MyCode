"""web agent 构造时传给工厂的运行时上下文。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..security import SecurityState


@dataclass
class AgentContext:
    ask_tool: Any = None
    security: Optional[SecurityState] = None
    approval: Optional[Callable[[str, str, str], bool]] = None
