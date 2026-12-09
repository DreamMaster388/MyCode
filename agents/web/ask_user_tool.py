"""AskUser 工具：把整批问题、选项与是否允许输入交给页面，等待用户回答。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

from ..tools.base import Tool, ToolParameter
from ..tools.errors import ToolErrorCode
from ..tools.response import ToolResponse

USER_CANCELLED = ToolErrorCode.USER_CANCELLED
CANCEL_TEXT = (
    "the user cancelled this AskUser call and does not want this question "
    "asked again in this run. Continue with a sensible default or explain "
    "what you need."
)
ASK_USER_TOOL_NAME = "AskUser"


@dataclass(frozen=True)
class AskUserQuestion:
    """一题：题面、选项与是否允许自由输入。"""

    question: str
    options: Tuple[str, ...]
    allow_input: bool


@dataclass(frozen=True)
class AskUserAnswer:
    """一题的答案，题面用于与提问对应。"""

    question: str
    answer: str


class AskUserCancelled(Exception):
    """用户取消了整批提问。"""


# requester(questions, source) -> 逐题答案；用户取消时抛 AskUserCancelled
Requester = Callable[
    [Tuple[AskUserQuestion, ...], str], List[AskUserAnswer]
]


class AskUserTool(Tool):
    """让模型在页面上一次向用户提出多个问题的内联交互工具。"""

    def __init__(self, requester: Requester) -> None:
        super().__init__(
            name=ASK_USER_TOOL_NAME,
            description=(
                "Ask the user one or more concise questions when you need "
                "confirmation, a choice, or missing information before "
                "proceeding. Put every open question into one call instead of "
                "asking them one by one. If a question offers options, the "
                "first option must be your recommendation and its label must "
                "end with \"(Recommended)\". The result contains one answer per "
                "question, in the same order. If the user cancels, the call "
                "fails; do not ask the same question again in this run — "
                "continue with a sensible default or explain what you need."
            ),
            expandable=False,
        )
        self._requester = requester

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="questions",
                type="array",
                description=(
                    "Questions to ask the user in this call. Include every "
                    "open question; do not split them into separate calls."
                ),
                required=True,
                items={
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "The specific question to ask the user.",
                        },
                        "options": {
                            "type": "array",
                            "description": (
                                "Choices to show the user. Omit or leave empty "
                                "only when allow_input is true. Put your "
                                "recommended option first and append "
                                "\"(Recommended)\" to its label."
                            ),
                            "items": {"type": "string"},
                        },
                        "allow_input": {
                            "type": "boolean",
                            "description": (
                                "Whether the user may type an answer instead of "
                                "choosing an option."
                            ),
                        },
                    },
                    "required": ["question", "allow_input"],
                },
            ),
        ]

    def run(self, parameters: Dict[str, Any], source: str = "model") -> ToolResponse:
        raw_questions = parameters.get("questions")
        if not isinstance(raw_questions, list) or not raw_questions:
            return ToolResponse.error(
                code=ToolErrorCode.INVALID_PARAM,
                message="缺少或非法的 questions: 必须是非空数组。",
            )

        questions: List[AskUserQuestion] = []
        for index, item in enumerate(raw_questions):
            if not isinstance(item, dict):
                return ToolResponse.error(
                    code=ToolErrorCode.INVALID_PARAM,
                    message=f"questions[{index}]: 必须是对象。",
                )

            question = item.get("question")
            if not isinstance(question, str) or not question.strip():
                return ToolResponse.error(
                    code=ToolErrorCode.INVALID_PARAM,
                    message=f"questions[{index}].question: 必须是非空字符串。",
                )

            allow_input = item.get("allow_input")
            if not isinstance(allow_input, bool):
                return ToolResponse.error(
                    code=ToolErrorCode.INVALID_PARAM,
                    message=(
                        f"questions[{index}].allow_input: 必须是布尔值。"
                    ),
                )

            if "options" in item:
                raw_options = item["options"]
                if not isinstance(raw_options, list):
                    return ToolResponse.error(
                        code=ToolErrorCode.INVALID_PARAM,
                        message=(
                            f"questions[{index}].options: 必须是字符串数组。"
                        ),
                    )
            else:
                raw_options = []
            if not raw_options and not allow_input:
                return ToolResponse.error(
                    code=ToolErrorCode.INVALID_PARAM,
                    message=(
                        f"questions[{index}].options: allow_input=false 时"
                        "至少需要一项。"
                    ),
                )

            options: List[str] = []
            for option in raw_options:
                if not isinstance(option, str) or not option.strip():
                    return ToolResponse.error(
                        code=ToolErrorCode.INVALID_PARAM,
                        message=(
                            f"questions[{index}].options: 数组中的每一项都必须是"
                            "非空字符串。"
                        ),
                    )
                if option not in options:
                    options.append(option)

            questions.append(
                AskUserQuestion(
                    question=question.strip(),
                    options=tuple(options),
                    allow_input=allow_input,
                )
            )

        try:
            answers = self._requester(tuple(questions), source)
        except AskUserCancelled:
            return ToolResponse.error(
                code=USER_CANCELLED,
                message=CANCEL_TEXT,
            )
        except Exception as exc:  # noqa: BLE001 - 交给模型的可读错误
            return ToolResponse.error(
                code=ToolErrorCode.EXECUTION_ERROR,
                message=f"等待用户回答失败: {exc}",
            )

        payload = [
            {"question": answer.question, "answer": answer.answer}
            for answer in answers
        ]
        return ToolResponse.success(
            text=json.dumps({"answers": payload}, ensure_ascii=False),
            data={"answers": payload},
        )
