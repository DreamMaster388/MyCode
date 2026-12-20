"""LLM响应对象定义"""

from dataclasses import dataclass, field
from enum import Enum


@dataclass
class ToolCall:
    """统一的工具调用对象"""

    id: str
    name: str
    arguments: str

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass
class LLMResponse:
    """一次模型调用的完整结果：非流式、带工具调用与流式 DONE 共用这一份定义。"""

    content: str
    model: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    latency_ms: int = 0
    reasoning_content: str | None = None
    finish_reason: str | None = None


class LLMStreamChunkType(str, Enum):
    """流式切片类型"""

    CONTENT = "content"  # 正文增量
    THINKING = "thinking"  # 思考/推理过程增量
    DONE = "done"  # 一轮结束：完整模型调用结果


@dataclass
class LLMStreamChunk:
    """流式调用返回的单个切片

    一次模型调用会吐出一串这类对象：
    - THINKING: 思考过程增量（仅 thinking model 有，text 为增量）
    - CONTENT:  正文增量（text 为增量）
    - DONE:     一轮结束，result 为完整模型调用结果（LLMResponse）

    非 DONE 切片只承载增量正文与思考，result 为 None；
    DONE 切片的 text 为空，结构化字段（tool_calls / usage /
    reasoning_content / finish_reason / latency_ms）全部在 result 里。
    """

    type: LLMStreamChunkType
    text: str = ""
    result: LLMResponse | None = None
