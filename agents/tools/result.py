"""工具调用结果

Agent 发起一次工具调用后的完整结果：状态、已渲染好的模型可见文本、失败原因。
工具自身的响应（ToolResponse）在构造时被压平：状态照抄，文本按既有文案渲染，
载荷（data/stats/context）丢弃。
"""

from dataclasses import dataclass
from enum import Enum

from .response import ToolResponse, ToolStatus


class ToolCallFailure(Enum):
    """调用级失败原因

    TOOL_ERROR 表示工具自身执行报错（响应状态为 error）；其余四种是调用层失败：
    无注册表、未知工具、参数非法、执行异常。
    """

    INVALID_ARGUMENTS = "invalid_arguments"  # 参数不是合法 JSON
    NO_REGISTRY = "no_registry"  # 未配置工具注册表
    UNKNOWN_TOOL = "unknown_tool"  # 注册表里查不到该工具
    EXECUTION_ERROR = "execution_error"  # 调用过程中抛出未捕获异常
    TOOL_ERROR = "tool_error"  # 工具自身返回错误响应


@dataclass(frozen=True)
class ToolCallResult:
    """工具调用结果

    不变量：failure 非空当且仅当 status 为 ERROR；该不变量只在本类的工厂里保证。
    """

    status: ToolStatus
    model_text: str
    failure: ToolCallFailure | None = None

    @classmethod
    def from_response(cls, response: ToolResponse) -> "ToolCallResult":
        """把工具自身的响应压平为调用结果，模型可见文案沿用既有渲染规则。"""
        if response.status is ToolStatus.ERROR:
            code = response.error_info.get("code", "UNKNOWN") if response.error_info else "UNKNOWN"
            return cls(
                status=ToolStatus.ERROR,
                model_text=f"❌ 错误 [{code}]: {response.text}",
                failure=ToolCallFailure.TOOL_ERROR,
            )
        if response.status is ToolStatus.PARTIAL:
            return cls(
                status=ToolStatus.PARTIAL,
                model_text=f"⚠️ 部分成功: {response.text}",
            )
        return cls(status=ToolStatus.SUCCESS, model_text=response.text)

    @classmethod
    def for_no_registry(cls) -> "ToolCallResult":
        return cls(
            status=ToolStatus.ERROR,
            model_text="❌ 错误：未配置工具注册表",
            failure=ToolCallFailure.NO_REGISTRY,
        )

    @classmethod
    def for_unknown_tool(cls, tool_name: str) -> "ToolCallResult":
        return cls(
            status=ToolStatus.ERROR,
            model_text=f"❌ 错误：未找到工具 '{tool_name}'",
            failure=ToolCallFailure.UNKNOWN_TOOL,
        )

    @classmethod
    def for_invalid_arguments(cls, error: Exception) -> "ToolCallResult":
        return cls(
            status=ToolStatus.ERROR,
            model_text=f"[出错] 工具参数格式错误: {error}",
            failure=ToolCallFailure.INVALID_ARGUMENTS,
        )

    @classmethod
    def for_exception(cls, error: Exception) -> "ToolCallResult":
        return cls(
            status=ToolStatus.ERROR,
            model_text=f"❌ 工具调用失败：{error}",
            failure=ToolCallFailure.EXECUTION_ERROR,
        )
