"""worker 诊断与上下文用量上报：纯函数从 RunResult 推导固定结构。"""

from __future__ import annotations

from typing import Any

from helpers import make_agent, stream_chunks

from agents.agent.run import ContextUsage, RunResult, RunStatus, TokenUsage, ToolOutcome, ToolUsage
from agents.core.llm_response import LLMResponse, ToolCall
from agents.tools.base import Tool, ToolParameter
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse, ToolStatus
from agents.tools.result import ToolCallFailure
from agents.tools.runtime import ToolRuntime
from eval.usage_summary import serialize_context_usage
from eval.worker_diagnostics import build_diagnostics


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
        self._tool_name = tool_name
        self._arguments = arguments

    def stream(self, messages, tools=None, tool_choice="auto", **kwargs):
        yield from stream_chunks(
            tool_calls=[ToolCall(id="c1", name=self._tool_name, arguments=self._arguments)],
            usage={
                "input_tokens": 10,
                "output_tokens": 1,
                "total_tokens": 11,
                "cache_hit_tokens": 0,
                "cache_hit_available": True,
            },
        )

    def invoke(self, messages, tools=None, tool_choice="auto", **kwargs):
        return LLMResponse(content="done", model=self.model, usage={})


def _agent(llm, tools=()):
    registry = ToolRegistry()
    for tool in tools:
        registry.register_tool(tool)
    return make_agent(
        llm,
        name="worker-check",
        tool_runtime=ToolRuntime(registry),
        max_steps=1,
    )


def _outcome(name, status, failure, count):
    return ToolOutcome(tool_name=name, status=status, failure=failure, count=count)


def _result(*outcomes):
    return RunResult(
        final_text="done",
        status=RunStatus.SUCCESS,
        steps=1,
        duration_seconds=0.1,
        usage=TokenUsage(0, 0, 0, 0, False),
        context_usage=ContextUsage(categories={}, tools={}, summary_calls=0),
        tool_outcomes=tuple(outcomes),
    )


def _collect(agent, text="go"):
    result = agent.run(text)
    return build_diagnostics(result)


# ------------------------------------------------------- 纯函数（事件 → 结果） --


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


def test_same_agent_two_runs_use_independent_results():
    agent = _agent(_ToolCallLLM(), [_OkTool()])

    first = _collect(agent)
    second = _collect(agent)

    assert first["tool_calls"] == {"Echo": 1}
    assert second["tool_calls"] == {"Echo": 1}


def test_build_diagnostics_strips_names_skips_invalid_and_keeps_order():
    result = _result(
        _outcome("  Bash  ", ToolStatus.SUCCESS, None, 2),
        _outcome("Echo", ToolStatus.ERROR, ToolCallFailure.INVALID_ARGUMENTS, 3),
        _outcome("Missing", ToolStatus.ERROR, ToolCallFailure.UNKNOWN_TOOL, 1),
        _outcome("Bash", ToolStatus.SUCCESS, None, 1),
    )

    diag = build_diagnostics(result)

    assert diag["tool_calls"] == {"Bash": 3, "Missing": 1}
    assert list(diag["tool_calls"]) == ["Bash", "Missing"]
    assert diag["bash_calls"] == 3
    assert diag["unknown_tools"] == 1
    assert diag["tool_errors"] == 1


def test_build_diagnostics_empty_result_is_all_zero():
    assert build_diagnostics(_result()) == {
        "tool_calls": {},
        "bash_calls": 0,
        "unknown_tools": 0,
        "tool_errors": 0,
    }


def test_serialize_context_usage_matches_report_shape():
    usage = ContextUsage(
        categories={"system": 3, "user": 7},
        tools={"Read": ToolUsage(input_tokens=5, calls=2)},
        summary_calls=1,
    )

    assert serialize_context_usage(usage) == {
        "categories": {"system": 3, "user": 7},
        "tools": {"Read": {"input_tokens": 5, "calls": 2}},
        "summary_calls": 1,
    }


def test_worker_diagnostics_skips_invalid_arguments_in_real_run():
    result = _agent(_ToolCallLLM("Echo", "{bad"), [_OkTool()]).run("go")

    assert build_diagnostics(result)["tool_calls"] == {}
    assert len(result.tool_outcomes) == 1
