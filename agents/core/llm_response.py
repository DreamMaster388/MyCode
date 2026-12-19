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
class LLMToolResponse:
    """统一的工具调用响应对象"""

    content: str | None
    tool_calls: list[ToolCall]
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: int = 0
    reasoning_content: str | None = None  # 新增：思考/推理过程
    finish_reason: str | None = None


@dataclass
class LLMResponse:
    """
    统一的LLM响应对象

    包含响应内容、推理过程（thinking model）、token使用统计、耗时等信息
    """

    content: str
    """ 回复内容 """

    model: str
    """ 实际使用的模型名称，方便进行成本核算 """

    usage: dict[str, int] = field(default_factory=dict)
    """ Token使用统计：{"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150} """
    """ Python 的默认参数在定义时求值，usage: Dict[str, int] = {} 会让所有实例共享同一个空字典对象，
    一个实例修改 usage 会影响其他实例（可变对象陷阱）。
    default_factory=dict 确保每次 __init__ 时都调用 dict()
    """

    latency_ms: int = 0
    """ 调用耗时（ms）"""

    reasoning_content: str | None = None
    """ 推理过程，只有思考模式有此字段 """

    def __str__(self):
        """向后兼容：直接打印返回content"""
        return self.content

    def __repr__(self):
        """详细信息展示，给开发者看，调试模式可以看见详细信息"""
        parts = [
            f"LLMResponse(model={self.model})",
            f"latency_ms={self.latency_ms}",
        ]
        if self.reasoning_content:
            parts.append(f"reasoning_content={self.reasoning_content}")
        parts.append(f"content={self.content}")

        return ", ".join(parts)

    def to_dict(self) -> dict:
        """转为字典格式，方便日志记录"""
        result = {
            "content": self.content,
            "model": self.model,
            "usage": self.usage,
            "latency_ms": self.latency_ms,
        }
        if self.reasoning_content:
            result["reasoning_content"] = self.reasoning_content

        return result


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
    - DONE:     一轮结束，result 为完整模型调用结果（LLMToolResponse）

    非 DONE 切片只承载增量正文与思考，result 为 None；
    DONE 切片的 text 为空，结构化字段（tool_calls / usage /
    reasoning_content / finish_reason / latency_ms）全部在 result 里。
    """

    type: LLMStreamChunkType
    text: str = ""
    result: LLMToolResponse | None = None

    def to_dict(self) -> dict:
        return {
            "type": self.type.value,
            "text": self.text,
            "result": None
            if self.result is None
            else {
                "content": self.result.content,
                "tool_calls": [tc.to_dict() for tc in self.result.tool_calls],
                "model": self.result.model,
                "usage": self.result.usage,
                "latency_ms": self.result.latency_ms,
                "reasoning_content": self.result.reasoning_content,
                "finish_reason": self.result.finish_reason,
            },
        }
