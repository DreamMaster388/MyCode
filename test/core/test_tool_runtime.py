"""工具运行时契约（Seam A）：schema 生成与一次工具调用的生产。"""

from typing import Any

from agents.core.llm_response import ToolCall
from agents.tools.base import Tool, ToolParameter
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse, ToolStatus
from agents.tools.result import ToolCallFailure, ToolCallResult
from agents.tools.runtime import ToolRuntime


class _EchoTool(Tool):
    def __init__(self, name: str = "Echo"):
        super().__init__(name, "回显参数")
        self.received: dict[str, Any] | None = None
        self.calls = 0

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        self.calls += 1
        self.received = parameters
        return ToolResponse.success("工具结果")

    def get_parameters(self) -> list[ToolParameter]:
        return [
            ToolParameter(name="count", type="integer", description="数量"),
            ToolParameter(name="tags", type="array", description="标签", items={"type": "string"}),
            ToolParameter(name="weird", type="unknown-type", description=""),
        ]


class _BoomTool(Tool):
    def __init__(self):
        super().__init__("Boom", "内部报错")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return ToolResponse.error(code="INVALID_PARAM", message="参数不对")

    def get_parameters(self) -> list[ToolParameter]:
        return []


class _RaisingRegistry(ToolRegistry):
    def execute_tool(self, name: str, input_text) -> ToolResponse:
        raise RuntimeError("boom")


def _registry(*tools: Tool) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register_tool(tool)
    return registry


def _call(name: str, arguments: str) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=arguments)


def test_empty_registry_yields_no_schema_and_no_registry_failure():
    runtime = ToolRuntime(None)

    assert runtime.tool_schemas() == []
    result = runtime.run_tool_call(_call("Echo", "{}"))
    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.NO_REGISTRY


def test_success_call_carries_tool_text_and_converts_argument_types():
    tool = _EchoTool()
    runtime = ToolRuntime(_registry(tool))

    result = runtime.run_tool_call(_call("Echo", '{"count":"3"}'))

    assert isinstance(result, ToolCallResult)
    assert result.status is ToolStatus.SUCCESS
    assert result.model_text == "工具结果"
    assert result.failure is None
    assert tool.received == {"count": 3}


def test_unknown_tool_is_identified_structurally():
    runtime = ToolRuntime(_registry(_EchoTool()))

    result = runtime.run_tool_call(_call("Missing", "{}"))

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.UNKNOWN_TOOL


def test_invalid_json_is_reported_before_registry_lookup():
    tool = _EchoTool()

    without_registry = ToolRuntime(None).run_tool_call(_call("Echo", "{bad"))
    with_unknown_tool = ToolRuntime(_registry(tool)).run_tool_call(_call("Missing", "{bad"))

    assert without_registry.failure is ToolCallFailure.INVALID_ARGUMENTS
    assert with_unknown_tool.failure is ToolCallFailure.INVALID_ARGUMENTS
    assert tool.calls == 0


def test_tool_internal_error_flattens_with_code_prefix():
    runtime = ToolRuntime(_registry(_BoomTool()))

    result = runtime.run_tool_call(_call("Boom", "{}"))

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.TOOL_ERROR
    assert result.model_text == "❌ 错误 [INVALID_PARAM]: 参数不对"


def test_execution_exception_is_reported_as_execution_error():
    registry = _RaisingRegistry()
    registry.register_tool(_EchoTool())
    runtime = ToolRuntime(registry)

    result = runtime.run_tool_call(_call("Echo", "{}"))

    assert result.status is ToolStatus.ERROR
    assert result.failure is ToolCallFailure.EXECUTION_ERROR
    assert "boom" in result.model_text


def test_schema_lists_tools_with_mapped_types_and_required_fields():
    runtime = ToolRuntime(_registry(_EchoTool()))

    schemas = runtime.tool_schemas()

    assert len(schemas) == 1
    function = schemas[0]["function"]
    assert function["name"] == "Echo"
    parameters = function["parameters"]
    assert set(parameters["properties"]) == {"count", "tags", "weird"}
    assert parameters["properties"]["count"]["type"] == "integer"
    assert parameters["properties"]["tags"]["type"] == "array"
    assert parameters["properties"]["tags"]["items"] == {"type": "string"}
    assert parameters["properties"]["weird"]["type"] == "string"
    assert set(parameters["required"]) == {"count", "tags", "weird"}
