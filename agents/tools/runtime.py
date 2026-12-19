"""工具运行时：一次工具调用的生产。

持有已装配好的工具注册表（允许为空，表示没有任何工具），负责工具 schema 生成、
参数 JSON 解析、注册表查找、参数类型转换、执行与产出工具调用结果。
唯一调用入口是 run_tool_call；不暴露注册入口，注册由调用方对注册表做。
"""

from __future__ import annotations

import json
from typing import Any

from ..core.llm_response import ToolCall
from .registry import ToolRegistry
from .result import ToolCallResult


class ToolRuntime:
    """工具运行时。"""

    def __init__(self, registry: ToolRegistry | None) -> None:
        self.registry = registry

    # ------------- 工具 schema -------------
    def tool_schemas(self) -> list[dict[str, Any]]:
        """构建工具 JSON Schema；空注册表时为空列表。"""
        if not self.registry:
            return []

        schemas: list[dict[str, Any]] = []
        for tool in self.registry.get_all_tools():
            properties: dict[str, Any] = {}
            required: list[str] = []

            try:
                parameters = tool.get_parameters()
            except Exception:
                parameters = []

            for param in parameters:
                properties[param.name] = {
                    "type": self._map_parameter_type(param.type),
                    "description": param.description or "",
                }
                if properties[param.name]["type"] == "array" and param.items is not None:
                    properties[param.name]["items"] = param.items
                if param.default is not None:
                    properties[param.name]["default"] = param.default
                if getattr(param, "required", True):
                    required.append(param.name)

            schema: dict[str, Any] = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": {"type": "object", "properties": properties},
                },
            }
            if required:
                schema["function"]["parameters"]["required"] = required
            schemas.append(schema)

        return schemas

    @staticmethod
    def _map_parameter_type(param_type: str) -> str:
        """将工具参数类型映射为 JSON Schema 允许的类型。"""
        normalized = (param_type or "").lower()
        if normalized in {"string", "number", "integer", "boolean", "array", "object"}:
            return normalized
        return "string"

    # ------------- 工具调用 -------------
    def run_tool_call(self, call: ToolCall) -> ToolCallResult:
        """执行一次工具调用并返回调用结果。

        分支顺序固定：参数非法 → 无注册表 → 未知工具 → 类型转换与执行 → 执行异常。
        """
        try:
            arguments = json.loads(call.arguments)
        except Exception as e:
            return ToolCallResult.for_invalid_arguments(e)

        if not self.registry:
            return ToolCallResult.for_no_registry()

        if not self.registry.get_tool(call.name):
            return ToolCallResult.for_unknown_tool(call.name)

        try:
            typed_arguments = self._convert_parameter_types(call.name, arguments)
            response = self.registry.execute_tool(call.name, typed_arguments)
            return ToolCallResult.from_response(response)
        except Exception as e:
            return ToolCallResult.for_exception(e)

    def _convert_parameter_types(
        self, tool_name: str, param_dict: dict[str, Any]
    ) -> dict[str, Any]:
        """根据工具定义转换参数类型；未声明的参数原样保留。"""
        if not self.registry:
            return param_dict

        tool = self.registry.get_tool(tool_name)
        if not tool:
            return param_dict

        try:
            tool_params = tool.get_parameters()
        except Exception:
            return param_dict

        type_mapping = {param.name: param.type for param in tool_params}
        converted: dict[str, Any] = {}

        for key, value in param_dict.items():
            param_type = type_mapping.get(key)
            if not param_type:
                converted[key] = value
                continue

            try:
                normalized = param_type.lower()
                if normalized in {"number", "float"}:
                    converted[key] = float(value)
                elif normalized in {"integer", "int"}:
                    converted[key] = int(value)
                elif normalized in {"boolean", "bool"}:
                    if isinstance(value, bool):
                        converted[key] = value
                    elif isinstance(value, (int, float)):
                        converted[key] = bool(value)
                    elif isinstance(value, str):
                        converted[key] = value.lower() in {"true", "1", "yes"}
                    else:
                        converted[key] = bool(value)
                else:
                    converted[key] = value
            except (TypeError, ValueError):
                converted[key] = value

        return converted


__all__ = ["ToolRuntime"]
