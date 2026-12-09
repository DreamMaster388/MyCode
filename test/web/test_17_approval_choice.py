"""17 审批复用 AskUser 的契约（Seam A）。"""
import json

import pytest

from agents.core.approval import ApprovalDecision, ApprovalRequest
from agents.fs import AccessKind, resolve_path
from agents.tools.errors import ToolErrorCode
from agents.tools.response import ToolResponse
from agents.web.approval import WebApprovalHandler
from agents.web.ask_user_tool import USER_CANCELLED


class FakeAskTool:
    """记录审批参数并返回预设整批答案。"""

    def __init__(self, answer="拒绝", error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def run(self, parameters, source="model"):
        self.calls.append((dict(parameters), source))
        if self.error is not None:
            return ToolResponse.error(code=self.error, message="cancelled")
        question = parameters["questions"][0]["question"]
        answers = [{"question": question, "answer": self.answer}]
        return ToolResponse.success(
            text=json.dumps({"answers": answers}, ensure_ascii=False),
            data={"answers": answers},
        )


def _request(tmp_path, kind=AccessKind.READ, tool_name="Read", mode="build"):
    outside = tmp_path / "outside"
    outside.mkdir(exist_ok=True)
    target = resolve_path(str(outside / "secret.txt"), str(tmp_path))
    return ApprovalRequest(
        kind=kind,
        target=target,
        tool_name=tool_name,
        mode=mode,
    )


@pytest.mark.parametrize(
    "answer, decision",
    [
        ("仅本次", ApprovalDecision.ONCE),
        ("永久允许", ApprovalDecision.ALWAYS),
        ("拒绝", ApprovalDecision.DENY),
        ("未知值", ApprovalDecision.DENY),
    ],
)
def test_handler_maps_options_to_decisions(tmp_path, answer, decision):
    handler = WebApprovalHandler(FakeAskTool(answer))

    assert handler.decide(_request(tmp_path)) is decision


def test_handler_treats_cancel_error_as_deny(tmp_path):
    handler = WebApprovalHandler(FakeAskTool(error=USER_CANCELLED))

    assert handler.decide(_request(tmp_path)) is ApprovalDecision.DENY


def test_handler_builds_single_question_and_forbids_free_input(tmp_path):
    tool = FakeAskTool("拒绝")
    handler = WebApprovalHandler(tool)

    handler.decide(_request(tmp_path))

    parameters, source = tool.calls[0]
    questions = parameters["questions"]
    assert len(questions) == 1
    question = questions[0]["question"]
    assert "Read" in question
    assert "读取" in question
    assert str(tmp_path / "outside" / "secret.txt") in question
    assert "永久允许将放行目录" in question
    assert str(tmp_path / "outside") in question
    assert "当前模式: build" in question
    assert questions[0]["options"] == ["仅本次", "永久允许", "拒绝"]
    assert questions[0]["allow_input"] is False
    assert source == "approval"


def test_handler_write_question_uses_write_label(tmp_path):
    tool = FakeAskTool("拒绝")
    handler = WebApprovalHandler(tool)

    handler.decide(_request(tmp_path, AccessKind.WRITE, "Write"))

    question = tool.calls[0][0]["questions"][0]["question"]
    assert "写入" in question
    assert "Write" in question


def test_handler_without_tool_stays_fail_closed(tmp_path):
    assert WebApprovalHandler().decide(_request(tmp_path)) is ApprovalDecision.DENY


def test_handler_exception_stays_fail_closed(tmp_path):
    class BrokenTool:
        def run(self, parameters, source="model"):
            raise RuntimeError("boom")

    assert WebApprovalHandler(BrokenTool()).decide(
        _request(tmp_path)
    ) is ApprovalDecision.DENY


def test_handler_unknown_error_is_deny(tmp_path):
    handler = WebApprovalHandler(
        FakeAskTool(error=ToolErrorCode.EXECUTION_ERROR)
    )

    assert handler.decide(_request(tmp_path)) is ApprovalDecision.DENY
