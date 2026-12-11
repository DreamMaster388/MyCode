from abc import ABC, abstractmethod
from typing import Optional, List, Dict, Any, TYPE_CHECKING

from .message import Message
from .llm import HelloAgentsLLM
from .app_config import Config
from .mode import ModeGuard

if TYPE_CHECKING:
    from ..tools.registry import ToolRegistry
    from ..observability.trace_logger import TraceLogger


class Agent(ABC):
    """Agent 基类

    集成能力：
    - HistoryManager: 原始记录与摘要存储
    - ContextBuilder: 上下文组装与 token 计量
    - TraceLogger: 可观测性（JSONL + HTML）
    - ToolRegistry: 工具管理（可选）
    """

    def __init__(
        self,
        name: str,
        llm: HelloAgentsLLM,
        system_prompt: Optional[str] = None,
        config: Optional[Config] = None,
        tool_registry: Optional['ToolRegistry'] = None,
        mode_guard: Optional['ModeGuard'] = None
    ):
        self.name = name
        self.llm = llm
        self.system_prompt = system_prompt
        self.config = config or Config()

        # 工具注册表(可选)
        self.tool_registry = tool_registry

        # 执行入口守卫: 未显式提供时默认 build; 要与工具共用同一 policy 请显式传入。
        self.mode_guard = mode_guard or ModeGuard()

        # 上下文工程组件：工厂按开关装配，关闭的功能不实例化
        from ..context.history import HistoryManager
        from ..context.factory import build_context_components

        self.history_manager = HistoryManager()
        components = build_context_components(
            self.config, self.history_manager, self.llm
        )
        self.context_builder = components.builder
        if components.recall_tool is not None and self.tool_registry is not None:
            self.tool_registry.register_tool(components.recall_tool)

        # 可观测性组件
        from ..observability.trace_logger import TraceLogger
        self.trace_logger: Optional[TraceLogger] = None
        if self.config.trace.enabled:
            self.trace_logger = TraceLogger(
                output_dir=self.config.trace.dir,
                sanitize=self.config.trace.sanitize,
                html_include_raw_response=self.config.trace.html_include_raw_response
            )
            # 记录会话开始
            self.trace_logger.log_event(
                "session_start",
                {
                    "agent_name": self.name,
                    "agent_type": self.__class__.__name__,
                    "config": self.config.model_dump()
                }
            )

        # 会话元数据
        from datetime import datetime

        self._session_metadata = {
            "created_at": datetime.now().isoformat(),
            "total_tokens": 0,
            "total_steps": 0,
            "duration_seconds": 0
        }

    @abstractmethod
    def run(self, input_text: str, **kwargs) -> str:
        """运行Agent（同步版本）"""
        pass

    def add_message(self, message: Message):
        """添加消息到历史记录"""
        self.history_manager.append(message)

    def __str__(self) -> str:
        return f"Agent(name={self.name}, model={self.llm.model})"

    def __repr__(self) -> str:
        return self.__str__()

    # ==================== 工具调用通用能力 ====================

    def _build_tool_schemas(self) -> List[Dict[str, Any]]:
        """构建工具 JSON Schema

        Returns:
            工具 schema 列表
        """
        if not self.tool_registry:
            return []

        schemas: List[Dict[str, Any]] = []

        for tool in self.tool_registry.get_all_tools():
            properties: Dict[str, Any] = {}
            required: List[str] = []

            try:
                parameters = tool.get_parameters()
            except Exception:
                parameters = []

            for param in parameters:
                properties[param.name] = {
                    "type": self._map_parameter_type(param.type),
                    "description": param.description or ""
                }
                if properties[param.name]["type"] == "array" and param.items is not None:
                    properties[param.name]["items"] = param.items
                if param.default is not None:
                    properties[param.name]["default"] = param.default
                if getattr(param, "required", True):
                    required.append(param.name)

            schema: Dict[str, Any] = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": {
                        "type": "object",
                        "properties": properties
                    }
                }
            }
            if required:
                schema["function"]["parameters"]["required"] = required
            schemas.append(schema)

        return schemas

    @staticmethod
    def _map_parameter_type(param_type: str) -> str:
        """将工具参数类型映射为 JSON Schema 允许的类型

        Args:
            param_type: 工具参数类型

        Returns:
            JSON Schema 类型
        """
        normalized = (param_type or "").lower()
        if normalized in {"string", "number", "integer", "boolean", "array", "object"}:
            return normalized
        return "string"

    def _convert_parameter_types(self, tool_name: str, param_dict: Dict[str, Any]) -> Dict[str, Any]:
        """根据工具定义转换参数类型

        Args:
            tool_name: 工具名称
            param_dict: 参数字典

        Returns:
            类型转换后的参数字典
        """
        if not self.tool_registry:
            return param_dict

        tool = self.tool_registry.get_tool(tool_name)
        if not tool:
            return param_dict

        try:
            tool_params = tool.get_parameters()
        except Exception:
            return param_dict

        type_mapping = {param.name: param.type for param in tool_params}
        converted: Dict[str, Any] = {}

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

    def _execute_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """执行工具调用并返回字符串结果

        Args:
            tool_name: 工具名称
            arguments: 工具参数

        Returns:
            工具执行结果（字符串格式）
        """
        if not self.tool_registry:
            return "❌ 错误：未配置工具注册表"

        tool = self.tool_registry.get_tool(tool_name)
        if not tool:
            return f"❌ 错误：未找到工具 '{tool_name}'"

        try:
            typed_arguments = self._convert_parameter_types(tool_name, arguments)
            response = self.tool_registry.execute_tool(tool_name, typed_arguments)

            # 根据状态添加前缀
            from ..tools.response import ToolStatus
            if response.status == ToolStatus.ERROR:
                error_code = response.error_info.get("code", "UNKNOWN") if response.error_info else "UNKNOWN"
                return f"❌ 错误 [{error_code}]: {response.text}"
            elif response.status == ToolStatus.PARTIAL:
                return f"⚠️ 部分成功: {response.text}"

            return response.text
        except Exception as e:
            return f"❌ 工具调用失败：{e}"
