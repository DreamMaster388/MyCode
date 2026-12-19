"""worker 诊断计数（Seam B：公开运行事件 → WorkerDiagnostics）。"""

from typing import Any

from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.tools.base import Tool, ToolParameter
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime
from eval.worker_diagnostics import WorkerDiagnostics


class _OkTool(Tool):
    def __init__(self):
        super().__init__("Echo", "回显")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return ToolResponse.success("ok")

    def get_parameters(self) -> list[ToolParameter]:
        return []


class _ErrorTool(Tool):
    def __init__(self):
        super().__init__("Echo", "报错")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return ToolResponse.error(code="INVALID_PARAM", message="参数不对")

    def get_parameters(self) -> list[ToolParameter]:
        return []


class _BashTool(Tool):
    def __init__(self):
        super().__init__("Bash", "命令行")

    def run(self, parameters: dict[str, Any]) -> ToolResponse:
        return ToolResponse.success("ok")

    def get_parameters(self) -> list[ToolParameter]:
        return []


class _ToolCallLLM:
    model = "fake-model"

    def __init__(self, tool_name="Echo", arguments="{}"):
        self._calls = 0
        self._tool_name = tool_name
        self._arguments = arguments

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        index = self._calls
        self._calls += 1
        if index % 2 == 0:
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[ToolCall(id="c1", name=self._tool_name, arguments=self._arguments)],
            )
        else:
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
            yield LLMStreamChunk(type=LLMStreamChunkType.DONE)


def _agent(llm, tools=()):
    registry = ToolRegistry()
    for tool in tools:
        registry.register_tool(tool)
    return CodeAgent(
        name="worker-check",
        llm=llm,
        config=Config(trace={"enabled": False}),
        tool_runtime=ToolRuntime(registry),
        max_steps=2,
    )


def _collect(agent, text="go"):
    diag = WorkerDiagnostics()
    for event in agent.stream_run(text):
        diag.record(event)
    return diag.to_dict()


def test_successful_call_counts_as_tool_call_only():
    diag = _collect(_agent(_ToolCallLLM(), [_OkTool()]))

    assert diag["tool_calls"] == {"Echo": 1}
    assert diag["tool_errors"] == 0
    assert diag["unknown_tools"] == 0


def test_tool_error_response_counts_as_tool_error():
    diag = _collect(_agent(_ToolCallLLM(), [_ErrorTool()]))

    assert diag["tool_errors"] == 1
    assert diag["unknown_tools"] == 0


def test_unknown_tool_counts_as_unknown_tool_and_error():
    diag = _collect(_agent(_ToolCallLLM("Missing"), [_OkTool()]))

    assert diag["unknown_tools"] == 1
    assert diag["tool_errors"] == 1


def test_bash_counter_is_case_insensitive():
    diag = _collect(_agent(_ToolCallLLM("Bash", '{"command": "pytest -q"}'), [_BashTool()]))

    assert diag["bash_calls"] == 1
    assert diag["tool_calls"] == {"Bash": 1}


def test_tool_name_key_keeps_original_case():
    class _EchoLowerTool(Tool):
        def __init__(self):
            super().__init__("echo", "小写 echo")

        def run(self, parameters: dict[str, Any]) -> ToolResponse:
            return ToolResponse.success("ok")

        def get_parameters(self) -> list[ToolParameter]:
            return []

    diag = _collect(_agent(_ToolCallLLM("echo"), [_EchoLowerTool()]))

    assert diag["tool_calls"] == {"echo": 1}


def test_unparsable_arguments_are_not_counted_at_all():
    diag = _collect(_agent(_ToolCallLLM("Echo", "{bad"), [_OkTool()]))

    assert diag["tool_calls"] == {}
    assert diag["tool_errors"] == 0
    assert diag["unknown_tools"] == 0


def test_successful_output_that_looks_like_an_error_is_not_counted():
    class _TrickyTool(Tool):
        def __init__(self):
            super().__init__("Echo", "输出里带错误字样")

        def run(self, parameters: dict[str, Any]) -> ToolResponse:
            return ToolResponse.success("❌ 未找到工具 'foo' 但这是正常输出")

        def get_parameters(self) -> list[ToolParameter]:
            return []

    diag = _collect(_agent(_ToolCallLLM(), [_TrickyTool()]))

    assert diag["tool_errors"] == 0
    assert diag["unknown_tools"] == 0


def test_registry_not_found_response_is_not_an_unknown_tool():
    class _NotFoundTool(Tool):
        def __init__(self):
            super().__init__("Echo", "注册表查不到")

        def run(self, parameters: dict[str, Any]) -> ToolResponse:
            return ToolResponse.error(code="NOT_FOUND", message="资源不存在")

        def get_parameters(self) -> list[ToolParameter]:
            return []

    diag = _collect(_agent(_ToolCallLLM(), [_NotFoundTool()]))

    assert diag["unknown_tools"] == 0
    assert diag["tool_errors"] == 1


def test_same_agent_two_runs_use_independent_components():
    agent = _agent(_ToolCallLLM(), [_OkTool()])

    first = _collect(agent)
    second = _collect(agent)

    assert first["tool_calls"] == {"Echo": 1}
    assert second["tool_calls"] == {"Echo": 1}


def test_component_keeps_accumulating_across_events():
    diag = WorkerDiagnostics()
    agent = _agent(_ToolCallLLM(), [_OkTool()])

    for _ in range(2):
        for event in agent.stream_run("go"):
            diag.record(event)

    assert diag.to_dict()["tool_calls"] == {"Echo": 2}
