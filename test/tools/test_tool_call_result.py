"""工具调用结果契约（Seam A）：压平工具响应与四个调用级失败工厂。"""

import dataclasses

from agents.tools.errors import ToolErrorCode
from agents.tools.response import ToolResponse, ToolStatus
from agents.tools.result import ToolCallFailure, ToolCallResult


def test_success_response_flattens_to_success_result():
    response = ToolResponse.success(text="工具结果", data={"k": 1})

    result = ToolCallResult.from_response(response)

    assert result.status is ToolStatus.SUCCESS
    assert result.model_text == "工具结果"
    assert result.failure is None


def test_partial_response_flattens_to_partial_result():
    response = ToolResponse.partial(text="截断了")

    result = ToolCallResult.from_response(response)

    assert result.status is ToolStatus.PARTIAL
    assert result.model_text == "⚠️ 部分成功: 截断了"
    assert result.failure is None


def test_error_response_flattens_with_code_prefix():
    response = ToolResponse.error(code=ToolErrorCode.NOT_FOUND, message="文件不存在")

    result = ToolCallResult.from_response(response)

    assert result.status is ToolStatus.ERROR
    assert result.model_text == "❌ 错误 [NOT_FOUND]: 文件不存在"
    assert result.failure is ToolCallFailure.TOOL_ERROR


def test_error_response_without_error_info_still_renders_unknown_code():
    response = ToolResponse(status=ToolStatus.ERROR, text="炸了")

    result = ToolCallResult.from_response(response)

    assert result.model_text == "❌ 错误 [UNKNOWN]: 炸了"
    assert result.failure is ToolCallFailure.TOOL_ERROR


def test_call_level_factories_produce_known_text_and_failure():
    no_registry = ToolCallResult.for_no_registry()
    assert no_registry.status is ToolStatus.ERROR
    assert no_registry.failure is ToolCallFailure.NO_REGISTRY
    assert no_registry.model_text == "❌ 错误：未配置工具注册表"

    unknown = ToolCallResult.for_unknown_tool("Nope")
    assert unknown.status is ToolStatus.ERROR
    assert unknown.failure is ToolCallFailure.UNKNOWN_TOOL
    assert unknown.model_text == "❌ 错误：未找到工具 'Nope'"

    bad_args = ToolCallResult.for_invalid_arguments(ValueError("bad json"))
    assert bad_args.status is ToolStatus.ERROR
    assert bad_args.failure is ToolCallFailure.INVALID_ARGUMENTS
    assert bad_args.model_text == "[出错] 工具参数格式错误: bad json"

    exploded = ToolCallResult.for_exception(RuntimeError("boom"))
    assert exploded.status is ToolStatus.ERROR
    assert exploded.failure is ToolCallFailure.EXECUTION_ERROR
    assert exploded.model_text == "❌ 工具调用失败：boom"


def test_failure_is_set_exactly_when_status_is_error():
    results = [
        ToolCallResult.from_response(ToolResponse.success("ok")),
        ToolCallResult.from_response(ToolResponse.partial("part")),
        ToolCallResult.from_response(ToolResponse.error(code="X", message="e")),
        ToolCallResult.for_no_registry(),
        ToolCallResult.for_unknown_tool("X"),
        ToolCallResult.for_invalid_arguments(ValueError("e")),
        ToolCallResult.for_exception(RuntimeError("e")),
    ]

    for result in results:
        assert (result.failure is not None) is (result.status is ToolStatus.ERROR)


def test_result_carries_only_three_fields():
    result = ToolCallResult.from_response(
        ToolResponse.success(text="ok", data={"secret": 1}, stats={"time_ms": 3})
    )

    assert [f.name for f in dataclasses.fields(ToolCallResult)] == [
        "status",
        "model_text",
        "failure",
    ]
    assert "secret" not in repr(result)
    assert "time_ms" not in repr(result)


def test_failure_enum_has_five_members():
    assert {member.value for member in ToolCallFailure} == {
        "invalid_arguments",
        "no_registry",
        "unknown_tool",
        "execution_error",
        "tool_error",
    }
