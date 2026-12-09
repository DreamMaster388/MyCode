"""05 web 审批：有交互工具时走选择卡片，无工具时 fail-closed。"""
import sys
import time

from fastapi.testclient import TestClient

from agents.core.approval import ApprovalDecision, ApprovalRequest
from agents.core.mode import ModeGuard
from agents.core.streaming import StreamEvent, StreamEventType
from agents.fs import AccessKind, build_policy, resolve_path
from agents.tools.builtin import ReadTool
from agents.tools.response import ToolResponse
from agents.web.app import create_app
from agents.web.approval import WebApprovalHandler
from agents.web.session import BindConfig, WebSession


class _RejectTool:
    """替身 AskUser：审批一律返回拒绝。"""

    def run(self, parameters, source="model"):
        answers = [{"question": parameters["questions"][0]["question"],
                    "answer": "拒绝"}]
        return ToolResponse.success(
            text='{"answers":[{"question":"q","answer":"拒绝"}]}',
            data={"answers": answers},
        )


def test_handler_denies_without_output():
    handler = WebApprovalHandler()
    request = ApprovalRequest(
        kind=AccessKind.READ,
        target=resolve_path("/etc/hostname", "."),
        tool_name="Read",
    )
    assert handler.decide(request) is ApprovalDecision.DENY


def test_handler_never_reads_stdin(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("web 模式不应读取 stdin")

    monkeypatch.setattr(sys, "stdin", type("NoStdin", (), {"readline": explode})())
    handler = WebApprovalHandler()
    request = ApprovalRequest(
        kind=AccessKind.READ,
        target=resolve_path("/etc/hostname", "."),
        tool_name="Read",
    )
    assert handler.decide(request) is ApprovalDecision.DENY


def test_real_tool_result_carries_denial(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    policy = build_policy("workspace-write", str(workspace))
    guard = ModeGuard(
        project_root=str(workspace),
        policy=policy,
        approval_handler=WebApprovalHandler(_RejectTool()),
    )
    tool = ReadTool(
        project_root=str(workspace),
        working_dir=str(workspace),
        policy=policy,
        policy_provider=guard.sandbox_policy,
        access_guard=guard,
    )

    result = tool.run({"path": str(outside)})
    content = getattr(result, "content", str(result))
    assert "approval denied" in content.lower() or "批准" in content
    assert guard.approved_read_roots == set()
    assert guard.approved_write_roots == set()


def test_denial_result_reaches_tool_event(tmp_path):
    root = tmp_path / "startup"
    (root / "proj").mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    class DenyingAgent:
        def finalize_trace(self):
            pass

        @property
        def mode_guard(self):
            return ModeGuard(project_root=str(root / "proj"))

        def stream_run(self, text):
            result = "❌ 错误 [ACCESS_DENIED]: approval denied"
            yield StreamEvent.create(
                StreamEventType.TOOL_CALL_START, "Fake", step=1,
                tool_call_id="c1", tool_name="Read",
                args={"path": str(outside)},
            )
            yield StreamEvent.create(
                StreamEventType.TOOL_CALL_FINISH, "Fake", step=1,
                tool_call_id="c1", tool_name="Read", result=result,
            )
            yield StreamEvent.create(
                StreamEventType.AGENT_FINISH, "Fake", status="success",
                final_text="done", step=1,
            )

    session = WebSession(
        root, BindConfig(),
        agent_builder=lambda ws, handler: DenyingAgent(),
    )
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    assert client.post("/api/chat", json={"text": "读项目外文件"}).status_code == 202

    deadline = time.time() + 5
    while session.running:
        assert time.time() < deadline
        time.sleep(0.01)

    events = session.event_snapshot()[0]
    tools = [event for event in events if event["type"] == "tool"]
    assert tools and "denied" in tools[0]["result"].lower()


def test_denied_request_does_not_extend_web_state(tmp_path):
    root = tmp_path / "startup"
    workspace = root / "proj"
    workspace.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    class GuardedAgent:
        def __init__(self, ws):
            self.guard = ModeGuard(
                project_root=str(ws),
                approval_handler=WebApprovalHandler(),
            )

        def finalize_trace(self):
            pass

        @property
        def mode_guard(self):
            return self.guard

    session = WebSession(
        root, BindConfig(),
        agent_builder=lambda ws, handler: GuardedAgent(ws),
    )
    client = TestClient(create_app(session))
    assert client.post("/api/workspaces", json={"path": "proj"}).status_code == 200

    decision = session.agent.mode_guard.request_access(
        ApprovalRequest(
            kind=AccessKind.READ,
            target=resolve_path(str(outside), str(workspace)),
            tool_name="Read",
        )
    )
    assert decision is ApprovalDecision.DENY
    state = client.get("/api/state").json()
    assert state["read_roots"] == []
    assert state["write_roots"] == []
