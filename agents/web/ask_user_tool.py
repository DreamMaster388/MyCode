"""AskUser 工具：把问题、选项与是否允许输入交给页面，等待用户回答。"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

from ..tools.base import Tool, ToolParameter
from ..tools.errors import ToolErrorCode
from ..tools.response import ToolResponse

CANCEL_TEXT = "用户取消了选择"
ASK_USER_TOOL_NAME = "AskUser"

# requester(question, options, allow_input, source) -> 用户答案或 CANCEL_TEXT
Requester = Callable[[str, List[str], bool, str], str]


class AskUserTool(Tool):
    """让模型在页面上向用户提问的内联交互工具。"""

    def __init__(self, requester: Requester) -> None:
        super().__init__(
            name=ASK_USER_TOOL_NAME,
            description=(
                "Ask the user to choose from a list of options, or to provide a short "
                "answer. Use it only when you need a decision you cannot make yourself. "
                "Ask one question at a time, and never use plain text to ask. "
                f"If the user cancels, the result is exactly \"{CANCEL_TEXT}\"."
            ),
            expandable=False,
        )
        self._requester = requester

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="question",
                type="string",
                description="要向用户提出的问题，写清需要决定什么。",
                required=True,
            ),
            ToolParameter(
                name="options",
                type="array",
                description="供用户选择的选项；至少一项，按显示顺序排列。",
                required=True,
                items={"type": "string"},
            ),
            ToolParameter(
                name="allow_input",
                type="boolean",
                description="是否允许用户输入选项之外的文本。",
                required=True,
            ),
        ]

    def run(self, parameters: Dict[str, Any], source: str = "model") -> ToolResponse:
        question = parameters.get("question")
        if not isinstance(question, str) or not question.strip():
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少或非法的 question: 必须是非空字符串。",
            )

        raw_options = parameters.get("options")
        if not isinstance(raw_options, list) or not raw_options:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少或非法的 options: 必须是非空字符串数组。",
            )

        options: List[str] = []
        for option in raw_options:
            if not isinstance(option, str) or not option.strip():
                return ToolResponse.error(
                    code=ToolErrorCode.INVALID_PARAM,
                    message="缺少或非法的 options: 数组中的每一项都必须是非空字符串。",
                )
            if option not in options:
                options.append(option)

        allow_input = parameters.get("allow_input")
        if not isinstance(allow_input, bool):
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少或非法的 allow_input: 必须是布尔值。",
            )

        try:
            answer = self._requester(
                question.strip(), options, allow_input, source
            )
        except Exception as exc:  # noqa: BLE001 - 交给模型的可读错误
            return ToolResponse.error(
                code=ToolErrorCode.EXECUTION_ERROR,
                message=f"等待用户选择失败: {exc}",
            )

        return ToolResponse.success(text=answer, data={"value": answer})
