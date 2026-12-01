"""05 web 审批拒绝说明：拒绝行进入输出流，工具结果也带拒绝信息。"""
import sys
import time

import pytest
from fastapi.testclient import TestClient

from agents.core.approval import ApprovalDecision, ApprovalRequest
from agents.core.mode import ModeGuard
from agents.fs import AccessKind, build_policy, resolve_path
from agents.tools.builtin import ReadTool
from agents.web.app import create_app
from agents.web.approval import WebApprovalHandler
from agents.web.session import BindConfig, WebSession


class ApprovingAgent:
    """替身 agent：运行时走一次审批，然后打印工具结果。"""

    def __init__(self):
        self.guard = ModeGuard()
        self.handler = None
        self.decision = None

    def finalize_trace(self):
        pass

    @property
    def mode_guard(self):
        return self.guard

    def stream_run(self, text, approval_handler=None):
        handler = self.handler
        request = ApprovalRequest(
            kind=AccessKind.READ,
            target=resolve_path("/etc/hostname", "."),
            tool_name="Read",
        )
        self.decision = handler.decide(request)
        print(f"==== Read tool call result ====\n结果: {self.decision.value}\n====")
        yield from ()


def test_handler_denies_and_emits_line():
    lines = []
    handler = WebApprovalHandler(emit=lines.append)
    request = ApprovalRequest(
        kind=AccessKind.READ,
        target=resolve_path("/etc/hostname", "."),
        tool_name="Read",
    )
    assert handler.decide(request) is ApprovalDecision.DENY
    assert len(lines) == 1
    assert "拒绝" in lines[0]
    assert "/etc/hostname" in lines[0]
    assert "Read" in lines[0]


def test_handler_never_reads_stdin(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("web 模式不应读取 stdin")

    monkeypatch.setattr(sys, "stdin", type("NoStdin", (), {"readline": explode})())
    handler = WebApprovalHandler(emit=lambda text: None)
    request = ApprovalRequest(
        kind=AccessKind.READ,
        target=resolve_path("/etc/hostname", "."),
        tool_name="Read",
    )
    assert handler.decide(request) is ApprovalDecision.DENY


def test_denial_line_reaches_chat_output(tmp_path):
    root = tmp_path / "startup"
    (root / "proj").mkdir(parents=True)
    holder = {}

    def builder(workspace, approval_handler):
        agent = ApprovingAgent()
        agent.handler = approval_handler
        holder["agent"] = agent
        return agent

    session = WebSession(root, BindConfig(), agent_builder=builder)
    client = TestClient(create_app(session))
    client.post("/api/workspaces", json={"path": "proj"})
    assert client.post("/api/chat", json={"text": "读项目外文件"}).status_code == 202

    deadline = time.time() + 5
    while session.running:
        assert time.time() < deadline
        time.sleep(0.01)

    assert holder["agent"].decision is ApprovalDecision.DENY
    output = session.output_text()
    assert "拒绝" in output
    assert "deny" in output


def test_real_tool_result_carries_denial_and_emits_line(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    lines = []
    handler = WebApprovalHandler(emit=lines.append)
    policy = build_policy("workspace-write", str(workspace))
    guard = ModeGuard(project_root=str(workspace), policy=policy, approval_handler=handler)
    tool = ReadTool(project_root=str(workspace), working_dir=str(workspace),
                    policy=policy, policy_provider=guard.sandbox_policy, access_guard=guard)

    result = tool.run({"path": str(outside)})
    content = getattr(result, "content", str(result))
    assert "approval denied" in content.lower() or "批准" in content
    assert lines and "拒绝" in lines[0]
