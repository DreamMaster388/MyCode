import time
from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional

from pydantic import BaseModel

from .response import ToolResponse
from .errors import ToolErrorCode


class ToolParameter(BaseModel):
    """工具参数定义"""
    name: str
    type: str
    description: str
    required: bool = True
    default: Any = None
    # 数组参数的元素 schema；None 表示不声明元素类型。
    items: Optional[Dict[str, Any]] = None

class Tool(ABC):
    """工具基类

    - run() 方法返回 ToolResponse 对象（而非字符串）
    - 提供 run_with_timing() 自动添加时间统计
    - 支持结构化的状态、数据和错误信息
    """

    # ── 能力元数据(供文件类工具做路径授权) ──
    # 路径访问类别: "read" 或 "write"; 文件类工具据此选择读/写授权。
    access_kind: str = "read"
    # 哪些参数是文件/目录路径; 文件类工具据此对每个路径参数做授权。
    path_params: tuple[str, ...] = ()

    def __init__(self, name: str, description: str) -> None:
        """初始化工具

        Args:
            name: 工具名称
            description: 工具描述
        """
        self.name = name
        self.description = description

    @abstractmethod
    def run(self, parameters: Dict[str, Any]) -> ToolResponse:
        """执行工具，返回 ToolResponse 对象

        使用便捷方法创建响应：
        - ToolResponse.success(text="...", data={...})
        - ToolResponse.partial(text="...", data={...})
        - ToolResponse.error(code="NOT_FOUND", message="...")

        Args:
            parameters: 工具参数字典

        Returns:
            ToolResponse: 标准化的工具响应对象
        """
        pass

    @abstractmethod
    def get_parameters(self) -> List[ToolParameter]:
        """获取工具参数定义"""
        pass

    def run_with_timing(self, parameters: Dict[str, Any]) -> ToolResponse:
        """执行工具并自动添加时间统计和上下文信息

        这个方法会：
        1. 记录执行开始时间
        2. 调用 run() 方法
        3. 计算执行时间并添加到 stats
        4. 添加参数到 context

        Args:
            parameters: 工具参数字典

        Returns:
            ToolResponse: 包含时间统计的响应对象
        """

        start = time.time()

        try:
            response = self.run(parameters)
        except ImportError as e:
            elapsed_ms = int((time.time() - start) * 1000)
            return ToolResponse.error(
                code=ToolErrorCode.INTERNAL_ERROR,
                message=f"工具执行时发生未处理的异常: {str(e)}",
                stats={"time_ms": elapsed_ms},
                context={"params_input": parameters, "tool_name": self.name},
            )

        elapsed_ms = int((time.time() - start) * 1000)

        # 添加时间统计
        if response.stats is None:
            response.stats = {}
        response.stats["time_ms"] = elapsed_ms

        # 添加上下文
        if response.context is None:
            response.context = {}
        response.context["params_input"] = parameters
        response.context["tool_name"] = self.name

        return response

    def __str__(self) -> str:
        return f"Tool(name={self.name})"

    def __repr__(self) -> str:
        return self.__str__()
