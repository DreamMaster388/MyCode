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


__all__ = [
    "make_agent",
    "make_config",
    "make_context_builder",
    "make_history",
]
