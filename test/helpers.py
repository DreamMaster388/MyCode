"""测试侧共享装配 helper。

集中提供默认的历史管理器、上下文构建器与 `CodeAgent` 工厂，
避免每个测试文件各写一套装配。生产代码不导入本模块。
"""

from __future__ import annotations

from typing import Any

from agents.agent.code_agent import CodeAgent
from agents.context.builder import ContextBuilder
from agents.context.factory import build_context_builder
from agents.context.history import HistoryManager
from agents.core.app_config import Config
from agents.core.llm_response import (
    LLMStreamChunk,
    LLMStreamChunkType,
    LLMToolResponse,
    ToolCall,
)
from agents.tools.runtime import ToolRuntime


def make_config(*, truncation: bool = False, summary: bool = False, **sections: Any) -> Config:
    """默认关闭 Trace 的测试配置，可按需打开截断/摘要或追加配置段。"""
    payload: dict[str, Any] = {
        "trace": {"enabled": False},
        "context": {
            "truncation": {"enabled": truncation},
            "summary": {"enabled": summary},
        },
    }
    payload.update(sections)
    return Config(**payload)


def make_history() -> HistoryManager:
    """一份空的历史管理器。"""
    return HistoryManager()


def make_context_builder(
    *,
    history: HistoryManager | None = None,
    llm: Any = None,
    truncation: bool = False,
    summary: bool = False,
    config: Config | None = None,
) -> ContextBuilder:
    """按开关装配的上下文构建器；history 可外部注入以共享同一份历史。

    直接给 config 时以其配置装配（忽略 truncation/summary 两个简化开关）。
    """
    resolved = config or make_config(truncation=truncation, summary=summary)
    return build_context_builder(resolved, history or HistoryManager(), llm)


def make_agent(
    llm: Any,
    *,
    tool_runtime: ToolRuntime | None = None,
    name: str = "test-agent",
    system_prompt: str | None = None,
    config: Config | None = None,
    context_builder: ContextBuilder | None = None,
    trace_logger: Any = None,
    history: HistoryManager | None = None,
    max_steps: int = 5,
    max_run_tokens: int = 0,
) -> CodeAgent:
    """用注入装配构造一个 `CodeAgent`（缺省无 Trace、无工具）。"""
    builder = context_builder or make_context_builder(history=history, llm=llm, config=config)
    return CodeAgent(
        name=name,
        llm=llm,
        system_prompt=system_prompt,
        context_builder=builder,
        trace_logger=trace_logger,
        tool_runtime=tool_runtime,
        max_steps=max_steps,
        max_run_tokens=max_run_tokens,
    )


def stream_chunks(
    *,
    text: str = "",
    reasoning: str = "",
    tool_calls: list[ToolCall] | None = None,
    usage: dict[str, int] | None = None,
    model: str = "fake-model",
    latency_ms: int = 0,
    finish_reason: str | None = None,
) -> list[LLMStreamChunk]:
    """按真实流式契约构造一次模型调用的切片序列。

    增量只承载正文与思考（THINKING/CONTENT 的 text），
    结构化字段全部在 DONE 的 result（LLMToolResponse）里。
    """
    chunks: list[LLMStreamChunk] = []
    if reasoning:
        chunks.append(LLMStreamChunk(type=LLMStreamChunkType.THINKING, text=reasoning))
    if text:
        chunks.append(LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text=text))
    chunks.append(
        LLMStreamChunk(
            type=LLMStreamChunkType.DONE,
            result=LLMToolResponse(
                content=text,
                tool_calls=list(tool_calls or []),
                model=model,
                usage=dict(usage or {}),
                latency_ms=latency_ms,
                reasoning_content=reasoning or None,
                finish_reason=finish_reason,
            ),
        )
    )
    return chunks


class StreamLLM:
    """按真实模型客户端契约返回切片的假 LLM。

    `rounds` 每项是一轮模型调用的返回值：
    - `list`：`stream_chunks(...)` 构造的一轮切片序列
    - `dict`：直接交给 `stream_chunks(**round_)` 构造
    """

    model = "fake-model"

    def __init__(self, rounds: list[Any], *, model: str = "fake-model"):
        self.model = model
        self.rounds = [
            stream_chunks(**{"model": model, **round_}) if isinstance(round_, dict) else round_
            for round_ in rounds
        ]
        self.invoke_calls = 0
        self.conclude_calls = 0
        self.calls = 0
        self.requests: list[list[dict[str, Any]]] = []

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        if not self.rounds:
            raise AssertionError("假 LLM 没有下一个待返回的轮次")
        self.calls += 1
        self.requests.append(list(messages))
        yield from self.rounds.pop(0)

    def invoke(self, *args, **kwargs):
        self.invoke_calls += 1
        raise AssertionError("本用例不应触发收尾")

    def invoke_with_tools(self, *args, **kwargs):
        self.conclude_calls += 1
        raise AssertionError("本用例不应触发收尾")


__all__ = [
    "StreamLLM",
    "make_agent",
    "make_config",
    "make_context_builder",
    "make_history",
    "stream_chunks",
]
