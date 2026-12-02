"""web 模式下的沙箱审批：不询问、不读 stdin，一律拒绝。

拒绝原因由工具自身的 ACCESS_DENIED 结果带回页面；审批器不再单独写输出。
"""
from __future__ import annotations

from ..core.approval import ApprovalDecision, ApprovalRequest


class WebApprovalHandler:
    """一律拒绝外部路径访问。"""

    def decide(self, request: ApprovalRequest) -> ApprovalDecision:
        return ApprovalDecision.DENY
