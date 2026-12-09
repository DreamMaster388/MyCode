"""文件工具的注册清单与机制清理验收。

Seam 只取公开边界：工具注册清单、以及写/编辑/读工具经审批的公开调用。
"""
import pytest

from agents.core.approval import ApprovalDecision
from agents.core.mode import AgentMode, ModeGuard
from agents.fs import SandboxMode, build_policy
from agents.tools.builtin import EditTool, ReadTool, WriteTool
from agents.tools.response import ToolStatus

_APPROVAL_MARKER = "[sandbox: approval denied]"


@pytest.fixture
def sandbox(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    return ws, outside


class ScriptedHandler:
    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.requests = []

    def decide(self, request):
        self.requests.append(request)
        if not self.decisions:
            return ApprovalDecision.DENY
        return self.decisions.pop(0)


def _policy(ws):
    return build_policy(SandboxMode.WORKSPACE_WRITE, str(ws))


def _guard(ws, handler):
    return ModeGuard(AgentMode.BUILD, project_root=str(ws), policy=_policy(ws),
                     approval_handler=handler)


def _tool(cls, ws, guard):
    return cls(project_root=str(ws), working_dir=str(ws), policy=_policy(ws),
               policy_provider=guard.sandbox_policy, access_guard=guard)


def test_builtin_package_has_no_multiedit():
    import agents.tools.builtin as builtin

    assert "MultiEditTool" not in getattr(builtin, "__all__", [])
    assert not hasattr(builtin, "MultiEditTool")


def test_multiedit_name_is_unknown_tool():
    from agents.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register_tool(ReadTool(project_root="."))

    assert registry.get_tool("MultiEdit") is None


def test_write_denied_outside(sandbox):
    ws, outside = sandbox
    guard = _guard(ws, ScriptedHandler(ApprovalDecision.DENY))
    tool = _tool(WriteTool, ws, guard)

    resp = tool.run({"path": str(outside / "new.txt"), "content": "x"})

    assert resp.status is ToolStatus.ERROR
    assert _APPROVAL_MARKER in resp.text
    assert not (outside / "new.txt").exists()


def test_write_once_approved_then_asks_again(sandbox):
    ws, outside = sandbox
    target = outside / "a.txt"
    target.write_text("old", encoding="utf-8")
    guard = _guard(ws, ScriptedHandler(ApprovalDecision.ONCE, ApprovalDecision.DENY))
    tool = _tool(WriteTool, ws, guard)

    assert tool.run({"path": str(target), "content": "one"}).status is ToolStatus.SUCCESS
    assert target.read_text(encoding="utf-8") == "one"

    second = tool.run({"path": str(target), "content": "two"})
    assert second.status is ToolStatus.ERROR
    assert _APPROVAL_MARKER in second.text


def test_write_always_approved_for_later_calls(sandbox):
    ws, outside = sandbox
    target = outside / "a.txt"
    target.write_text("old", encoding="utf-8")
    guard = _guard(ws, ScriptedHandler(ApprovalDecision.ALWAYS))
    tool = _tool(WriteTool, ws, guard)

    assert tool.run({"path": str(target), "content": "one"}).status is ToolStatus.SUCCESS
    assert tool.run({"path": str(target), "content": "two"}).status is ToolStatus.SUCCESS
    assert target.read_text(encoding="utf-8") == "two"


def test_edit_denied_outside(sandbox):
    ws, outside = sandbox
    guard = _guard(ws, ScriptedHandler(ApprovalDecision.DENY))
    tool = _tool(EditTool, ws, guard)

    resp = tool.run({"path": str(outside / "secret.txt"),
                     "old_string": "secret", "new_string": "x"})

    assert resp.status is ToolStatus.ERROR
    assert _APPROVAL_MARKER in resp.text
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "secret"
