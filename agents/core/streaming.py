"""流式事件：CodeAgent 与 Web 会话之间的事件契约。"""

import time
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Any


class StreamEventType(Enum):
    """流式事件类型"""
    AGENT_FINISH = "agent_finish"
    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_FINISH = "tool_call_finish"
    LLM_CHUNK = "llm_chunk"  # LLM 流式输出的文本块
    THINKING = "thinking"  # Agent 思考过程
    ERROR = "error"


@dataclass
class StreamEvent:
    """流式事件"""
    type: StreamEventType
    timestamp: float
    agent_name: str
    data: Dict[str, Any]

    @classmethod
    def create(cls, event_type: StreamEventType, agent_name: str, **data) -> 'StreamEvent':
        """创建事件"""
        return cls(
            type=event_type,
            timestamp=time.time(),
            agent_name=agent_name,
            data=data
        )
