"""文件工具共用的路径解析与访问判定。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

from ...security import AccessKind, AccessPolicy, Verdict, decide
from ..errors import ToolErrorCode
from ..response import ToolResponse

DENIAL_MARKER = "[sandbox: file access denied]"


class PathTool:
    """按工作目录解析相对路径，并用当前策略判定读写。"""

    name: str
    project_root: Path
    working_dir: Path

    def _init_paths(self, project_root=".", working_dir=None,
                    policy_provider: Optional[Callable[[], AccessPolicy]] = None,
                    approval: Optional[Callable[[str, str, str], bool]] = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.working_dir = (
            Path(working_dir).resolve() if working_dir else self.project_root
        )
        self._policy_provider = policy_provider
        self._approval = approval

    def _resolve(self, path: str) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = self.working_dir / candidate
        return Path(os.path.realpath(candidate))

    def _display_path(self, path: Path) -> str:
        try:
            return str(Path(path).relative_to(self.working_dir)).replace(os.sep, "/")
        except ValueError:
            return str(path)

    def _current_policy(self) -> AccessPolicy:
        if self._policy_provider is not None:
            try:
                return self._policy_provider()
            except Exception:
                pass
        return AccessPolicy(workspace=str(self.project_root))

    def _check_access(self, kind: AccessKind, path: Path) -> Optional[ToolResponse]:
        verdict = decide(self._current_policy(), kind, str(path))
        if verdict is Verdict.ALLOW:
            return None
        if verdict is Verdict.ASK and self._approval is not None:
            try:
                allowed = self._approval(kind, str(path), self.name)
            except Exception:
                allowed = False
            if allowed:
                return None
        action = "读取" if kind == "read" else "写入"
        if verdict is Verdict.DENY:
            message = f"{DENIAL_MARKER} {action} '{path}' 被策略拒绝。不要换写法绕过。"
        else:
            message = (
                f"{DENIAL_MARKER} {action} '{path}' 需要用户批准；当前不可用。"
                "不要换写法绕过。"
            )
        return ToolResponse.error(code=ToolErrorCode.ACCESS_DENIED, message=message)
