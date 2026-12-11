"""上下文组件工厂：按配置在构造期装配 pruner、summarizer 与 Recall 工具。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..core.app_config import Config
from .builder import ContextBuilder
from .history import HistoryManager
from .pruner import ContextPruner
from .summary import ContextSummarizer


@dataclass(frozen=True)
class ContextComponents:
    builder: ContextBuilder
    recall_tool: Optional[object] = None


def build_context_components(
    config: Config,
    history: HistoryManager,
    llm=None,
) -> ContextComponents:
    """关闭的功能不实例化、不注册；打开的功能接入 builder 或工具集。"""
    pruner = ContextPruner(config) if config.context.truncation.enabled else None
    summarizer = (
        ContextSummarizer(config, llm) if config.context.summary.enabled else None
    )
    builder = ContextBuilder(
        history,
        config,
        pruner=pruner,
        summarizer=summarizer,
    )

    recall_tool = None
    if config.context.recall.enabled:
        from ..tools.builtin.recall_tool import RecallTool

        recall_tool = RecallTool(history)

    return ContextComponents(builder=builder, recall_tool=recall_tool)


__all__ = ["ContextComponents", "build_context_components"]
