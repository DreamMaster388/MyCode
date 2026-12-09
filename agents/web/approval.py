"""web 模式下的沙箱审批：通过页面选择卡片向用户询问。"""
from __future__ import annotations

from typing import Any, Optional

from ..core.approval import ApprovalDecision, ApprovalRequest, approval_root
from ..fs import AccessKind
from ..tools.response import ToolStatus

ONCE_LABEL = "仅本次"
ALWAYS_LABEL = "永久允许"
DENY_LABEL = "拒绝"

_DECISIONS = {
    ONCE_LABEL: ApprovalDecision.ONCE,
    ALWAYS_LABEL: ApprovalDecision.ALWAYS,
    DENY_LABEL: ApprovalDecision.DENY,
}


class WebApprovalHandler:
    """把外部路径访问交给页面审批；没有交互工具时 fail-closed。"""

    def __init__(self, ask_tool: Optional[Any] = None) -> None:
        self.ask_tool = ask_tool

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        if self.ask_tool is None:
            return ApprovalDecision.DENY
        try:
            response = self.ask_tool.run(
                {
                    "questions": [{
                        "question": self._question(request),
                        "options": [ONCE_LABEL, ALWAYS_LABEL, DENY_LABEL],
                        "allow_input": False,
                    }],
                },
                source="approval",
            )
        except Exception:  # noqa: BLE001 - 审批必须 fail-closed
            return ApprovalDecision.DENY
        if response.status is not ToolStatus.SUCCESS:
            return ApprovalDecision.DENY
        answers = response.data.get("answers")
        if not isinstance(answers, list) or len(answers) != 1:
            return ApprovalDecision.DENY
        item = answers[0]
        if not isinstance(item, dict):
            return ApprovalDecision.DENY
        return _DECISIONS.get(item.get("answer"), ApprovalDecision.DENY)

    @staticmethod
    def _question(request: ApprovalRequest) -> str:
        kind = (
            request.kind
            if isinstance(request.kind, AccessKind)
            else AccessKind(request.kind)
        )
        action = "读取" if kind is AccessKind.READ else "写入"
        root = approval_root(request.target)
        lines = [
            f"工具 '{request.tool_name}' 请求{action}工作区外路径:",
            f"  {request.target.display_path}",
            "永久允许将放行目录:",
            f"  {root.display_path}",
        ]
        if request.detail:
            lines.append(f"说明: {request.detail}")
        if request.mode:
            lines.append(f"当前模式: {request.mode}")
        return "\n".join(lines)
