"""web 侧审批：把 ASK 交给页面选择卡片，永久允许写入 grant。"""
from __future__ import annotations

from typing import Any, Optional

from ..security import SecurityState, grant_root
from ..tools.response import ToolStatus

ONCE_LABEL = "仅本次"
ALWAYS_LABEL = "永久允许"
DENY_LABEL = "拒绝"


class WebApprovalHandler:
    """一次 ask 的处理：仅本次放行、永久允许并写 grant、拒绝。"""

    def __init__(self, state: SecurityState, ask_tool: Optional[Any] = None) -> None:
        self.state = state
        self.ask_tool = ask_tool

    def request(self, kind: str, path: str, tool_name: str) -> bool:
        if self.ask_tool is None:
            return False
        try:
            response = self.ask_tool.run(
                {
                    "questions": [{
                        "question": self._question(kind, path, tool_name),
                        "options": [ONCE_LABEL, ALWAYS_LABEL, DENY_LABEL],
                        "allow_input": False,
                    }],
                },
                source="approval",
            )
        except Exception:  # noqa: BLE001 - 审批必须 fail-closed
            return False
        if response.status is not ToolStatus.SUCCESS:
            return False
        data = response.data or {}
        answers = data.get("answers")
        if not isinstance(answers, list) or len(answers) != 1:
            return False
        item = answers[0]
        if not isinstance(item, dict):
            return False
        answer = item.get("answer")
        if answer == ALWAYS_LABEL:
            root = grant_root(path)
            if kind == "read":
                self.state.add_read_grant(root)
            else:
                self.state.add_write_grant(root)
            return True
        return answer == ONCE_LABEL

    def _question(self, kind: str, path: str, tool_name: str) -> str:
        action = "读取" if kind == "read" else "写入"
        lines = [
            f"工具 '{tool_name}' 请求{action}工作区外路径:",
            f"  {path}",
            "永久允许将放行目录:",
            f"  {grant_root(path)}",
            f"当前模式: {self.state.preset}",
        ]
        return "\n".join(lines)
