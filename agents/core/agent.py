from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Optional

from .app_config import Config
from .llm import HelloAgentsLLM
from .message import Message

if TYPE_CHECKING:
    from ..agent.run import RunResult
    from ..context.history import HistoryManager


class Agent(ABC):
    """Agent 基类

    集成能力：
    - HistoryManager: 原始记录与摘要存储
    - ContextBuilder: 上下文组装与 token 计量
    - TraceLogger: 可观测性（JSONL + HTML）
    """

    def __init__(
        self,
        name: str,
        llm: HelloAgentsLLM,
        system_prompt: str | None = None,
        config: Config | None = None,
        history_manager: Optional["HistoryManager"] = None,
    ):
        self.name = name
        self.llm = llm
        self.system_prompt = system_prompt
        self.config = config or Config()

        # 上下文工程组件：工厂按开关装配，关闭的功能不实例化
        from ..context.factory import build_context_builder
        from ..context.history import HistoryManager

        self.history_manager = history_manager or HistoryManager()
        self.context_builder = build_context_builder(self.config, self.history_manager, self.llm)

        # 可观测性组件
        from ..observability.trace_logger import TraceLogger

        self.trace_logger: TraceLogger | None = None
        if self.config.trace.enabled:
            self.trace_logger = TraceLogger(
                output_dir=self.config.trace.dir,
                sanitize=self.config.trace.sanitize,
                html_include_raw_response=self.config.trace.html_include_raw_response,
            )
            # 记录会话开始
            self.trace_logger.log_event(
                "session_start",
                {
                    "agent_name": self.name,
                    "agent_type": self.__class__.__name__,
                    "config": self.config.model_dump(),
                },
            )

    @abstractmethod
    def run(self, input_text: str, **kwargs) -> "RunResult":
        """运行Agent（非流式入口），返回本次运行结果"""
        pass

    def add_message(self, message: Message):
        """添加消息到历史记录"""
        self.history_manager.append(message)

    def __str__(self) -> str:
        return f"Agent(name={self.name}, model={self.llm.model})"

    def __repr__(self) -> str:
        return self.__str__()
