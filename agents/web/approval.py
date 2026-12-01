"""web 模式下的沙箱审批：不询问、不读 stdin，拒绝并回显一行说明。"""
from __future__ import annotations

import sys
from typing import Callable, Optional

from ..core.approval import ApprovalDecision, ApprovalRequest
from ..fs import AccessKind


class WebApprovalHandler:
    """一律拒绝外部路径访问，并把拒绝原因写进应用输出流。

    输出走 stderr：运行期间 stderr 已被 tee 到浏览器缓冲，终端同时保留。
    """

    def __init__(self, emit: Optional[Callable[[str], None]] = None) -> None:
        self._emit = emit or _default_emit

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        kind = request.kind if isinstance(request.kind, AccessKind) else AccessKind(request.kind)
        label = "读取" if kind is AccessKind.READ else "写入"
        self._emit(
            f"[sandbox] 外部路径访问已拒绝（web 模式不询问）: "
            f"{label} {request.target.display_path}（工具 {request.tool_name}）\n"
        )
        return ApprovalDecision.DENY


def _default_emit(text: str) -> None:
    sys.stderr.write(text)
    sys.stderr.flush()
