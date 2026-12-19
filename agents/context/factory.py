"""上下文构建工厂：按配置在构造期装配 pruner 与 summarizer。"""

from __future__ import annotations

from ..core.app_config import Config
from .builder import ContextBuilder
from .history import HistoryManager
from .pruner import ContextPruner
from .summary import ContextSummarizer


def build_context_builder(
    config: Config,
    history: HistoryManager,
    llm=None,
) -> ContextBuilder:
    """关闭的功能不实例化；打开的功能接入 builder。"""
    pruner = ContextPruner(config) if config.context.truncation.enabled else None
    summarizer = ContextSummarizer(config, llm) if config.context.summary.enabled else None
    return ContextBuilder(
        history,
        config,
        pruner=pruner,
        summarizer=summarizer,
    )


__all__ = ["build_context_builder"]
