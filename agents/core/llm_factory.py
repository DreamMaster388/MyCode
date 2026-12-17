"""按统一配置构造 LLM 客户端；密钥仍由 HelloAgentsLLM 从环境变量读取。"""

from __future__ import annotations

from typing import Optional, Type

from .app_config import Config
from .llm import HelloAgentsLLM
from .llm_error import RetryConfig


def build_llm(
    config: Config,
    llm_cls: Optional[Type[HelloAgentsLLM]] = None,
) -> HelloAgentsLLM:
    cls = llm_cls or HelloAgentsLLM
    return cls(
        model=config.llm.model,
        base_url=config.llm.base_url,
        temperature=config.llm.temperature,
        max_tokens=config.llm.max_tokens,
        time_out=config.llm.timeout,
        retry_config=RetryConfig(**config.llm.retry.model_dump()),
    )


__all__ = ["build_llm"]
