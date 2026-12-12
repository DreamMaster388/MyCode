"""08 审批：ASK 进入选择卡片，once/always/deny 与 grant 落库。"""
from pathlib import Path

import pytest

from agents.security import SecurityState
from agents.tools.builtin import ReadTool
from agents.tools.response import ToolResponse, ToolStatus
from agents.web.approval import ALWAYS_LABEL, DENY_LABEL, ONCE_LABEL, WebApprovalHandler


class FakeAsk:
    def __init__(self, answer):
        self.answers = list(answer) if isinstance(answer, list) else [answer]
        self.calls = []

    def run(self, parameters, source="model"):
        self.calls.append({"parameters": parameters, "source": source})
        question = parameters["questions"][0]["question"]
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return ToolResponse.success(
            text="{}",
            data={"answers": [{"question": question, "answer": answer}]},
        )


@pytest.fixture
def outside(tmp_path):
    out = tmp_path / "outside"
    out.mkdir()
    (out / "secret.txt").write_text("secret", encoding="utf-8")
    return out


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _read(ws, state, handler, path):
    provider = lambda: state.policy(str(ws))
    return ReadTool(
        project_root=str(ws), working_dir=str(ws),
        policy_provider=provider, approval=handler.request,
    ).run({"path": path})


def test_once_allows_only_this_call(workspace, outside):
    state = SecurityState("build")
    handler = WebApprovalHandler(state, FakeAsk([ONCE_LABEL, DENY_LABEL]))

    assert _read(workspace, state, handler, str(outside / "secret.txt")).status is ToolStatus.SUCCESS
    assert state.read_grants == set()

    denied = _read(workspace, state, handler, str(outside / "secret.txt"))
    assert denied.status is ToolStatus.ERROR


def test_always_adds_directory_grant_and_stops_asking(workspace, outside):
    state = SecurityState("build")
    ask = FakeAsk(ALWAYS_LABEL)
    handler = WebApprovalHandler(state, ask)

    assert _read(workspace, state, handler, str(outside / "secret.txt")).status is ToolStatus.SUCCESS
    assert str(outside.resolve()) in state.read_grants

    assert _read(workspace, state, handler, str(outside / "secret.txt")).status is ToolStatus.SUCCESS
    assert len(ask.calls) == 1


def test_deny_returns_access_denied(workspace, outside):
    state = SecurityState("build")
    handler = WebApprovalHandler(state, FakeAsk(DENY_LABEL))

    response = _read(workspace, state, handler, str(outside / "secret.txt"))

    assert response.status is ToolStatus.ERROR
    assert response.error_info["code"] == "ACCESS_DENIED"
    assert state.read_grants == set()


def test_question_mentions_tool_path_grant_dir_and_mode(workspace, outside):
    state = SecurityState("build")
    ask = FakeAsk(DENY_LABEL)
    handler = WebApprovalHandler(state, ask)

    handler.request("write", str(outside / "new.txt"), "Write")

    question = ask.calls[0]["parameters"]["questions"][0]["question"]
    assert ask.calls[0]["source"] == "approval"
    assert "Write" in question
    assert str(outside / "new.txt") in question
    assert str(outside.resolve()) in question
    assert "build" in question


def test_missing_or_broken_ask_tool_fails_closed(outside):
    state = SecurityState("build")
    assert WebApprovalHandler(state, None).request("read", str(outside), "Read") is False

    class Boom:
        def run(self, *args, **kwargs):
            raise RuntimeError("boom")

    assert WebApprovalHandler(state, Boom()).request("read", str(outside), "Read") is False


def test_approval_card_template_marks_approval_source():
    html = (
        Path(__file__).resolve().parents[2]
        / "agents" / "web" / "static" / "index.html"
    ).read_text(encoding="utf-8")

    assert "event.source === 'approval'" in html
    assert "权限审批" in html
    assert ".event.choice.approval" in html
