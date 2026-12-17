"""工具注册表：注册、查找、执行与列举。"""
import json
from typing import Optional

from .base import Tool
from .circuit_breaker import CircuitBreaker
from .errors import ToolErrorCode
from .response import ToolResponse


class ToolRegistry:
    """工具注册表。

    工具按注册名保存，查找大小写不敏感；执行时受熔断器保护。
    """

    def __init__(self, circuit_breaker: Optional[CircuitBreaker] = None):
        self._tools: dict[str, Tool] = {}

        # 工具名大小写索引: 小写名 -> 注册时的规范名，用于大小写不敏感查找。
        self._name_index: dict[str, str] = {}

        # 熔断器（默认启用）
        self.circuit_breaker = circuit_breaker or CircuitBreaker()

    def _index_name(self, name: str) -> None:
        """登记工具名到大小写索引；同名不同大小写时告警。"""
        key = name.lower()
        existing = self._name_index.get(key)
        if existing is not None and existing != name:
            print(f"⚠️ 警告：工具名 '{name}' 与 '{existing}' 大小写冲突，将覆盖前者。")
        self._name_index[key] = name

    def _canonical(self, name: str) -> Optional[str]:
        """把任意大小写的工具名解析为注册时的规范名（大小写不敏感）。"""
        if name in self._tools:
            return name
        canonical = self._name_index.get(name.lower())
        if canonical is not None and canonical in self._tools:
            return canonical
        return None

    def register_tool(self, tool: Tool) -> None:
        """注册 Tool 对象；同名注册会覆盖并告警。"""
        if tool.name in self._tools:
            print(f"⚠️ 警告：工具 '{tool.name}' 已存在，将被覆盖。")

        self._tools[tool.name] = tool
        self._index_name(tool.name)
        print(f"✅ 工具 '{tool.name}' 已注册。")

    def get_tool(self, name: str) -> Optional[Tool]:
        """获取 Tool 对象（大小写不敏感）。"""
        canonical = self._canonical(name)
        return self._tools.get(canonical) if canonical else None

    def execute_tool(self, name: str, input_text) -> ToolResponse:
        """
        执行工具，返回 ToolResponse 对象（带熔断器保护）

        Args:
            name: 工具名称
            input_text: 输入参数

        Returns:
            ToolResponse: 标准化的工具响应对象
        """

        # 大小写不敏感解析为注册时的规范名；未注册时回退原名。
        canonical = self._canonical(name) or name

        if self.circuit_breaker.is_open(canonical):
            status = self.circuit_breaker.get_status(canonical)
            return ToolResponse.error(
                code=ToolErrorCode.CIRCUIT_OPEN,
                message=f"工具 '{name}' 当前被禁用，由于连续失败。{status['recover_in_seconds']} 秒后可用。",
                context={
                    "tool_name": name,
                    "circuit_status": status
                }
            )

        if canonical not in self._tools:
            response = ToolResponse.error(
                code=ToolErrorCode.NOT_FOUND,
                message=f"未找到名为 '{name}' 的工具",
                context={"tool_name": name}
            )
        else:
            tool = self._tools[canonical]
            try:
                # 解析参数（支持 JSON 字符串或字典）
                if isinstance(input_text, str):
                    try:
                        parameters = json.loads(input_text)
                    except json.JSONDecodeError:
                        # 如果不是 JSON，作为普通字符串处理
                        parameters = {"input": input_text}
                elif isinstance(input_text, dict):
                    parameters = input_text
                else:
                    parameters = {"input": str(input_text)}

                # 使用 run_with_timing 自动添加时间统计
                response = tool.run_with_timing(parameters)
            except Exception as e:
                response = ToolResponse.error(
                    code=ToolErrorCode.EXECUTION_ERROR,
                    message=f"执行工具 '{name}' 时发生异常: {str(e)}",
                    context={"tool_name": name, "input": input_text}
                )

        # 记录熔断器结果
        self.circuit_breaker.record_result(canonical, response)

        return response

    def get_all_tools(self) -> list[Tool]:
        """获取所有 Tool 对象"""
        return list(self._tools.values())


# 全局工具注册表
global_registry = ToolRegistry()
