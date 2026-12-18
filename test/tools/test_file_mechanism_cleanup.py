"""文件工具的注册清单。"""

from agents.tools.builtin import ReadTool
from agents.tools.registry import ToolRegistry


def test_builtin_package_has_no_multiedit():
    import agents.tools.builtin as builtin

    assert "MultiEditTool" not in getattr(builtin, "__all__", [])
    assert not hasattr(builtin, "MultiEditTool")


def test_multiedit_name_is_unknown_tool():
    registry = ToolRegistry()
    registry.register_tool(ReadTool(project_root="."))

    assert registry.get_tool("MultiEdit") is None
