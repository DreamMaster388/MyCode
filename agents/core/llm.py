import os
import random
import time
from collections.abc import Iterator

from .exceptions import HelloAgentsException, LLMException
from .llm_adapters import BaseLLMAdapter, OpenAIAdapter
from .llm_error import RetryConfig
from .llm_response import LLMResponse, LLMStreamChunk, LLMToolResponse


class HelloAgentsLLM:
    """
    HelloAgents统一LLM客户端

    - 统一配置：模型、地址、超时来自 Config，API key 来自环境变量
    - 用量统计：返回 token 使用量与耗时
    - 思考模型：按响应字段识别推理过程，不看模型名
    - 接口：OpenAI 兼容格式（DeepSeek、Qwen、Kimi、智谱、Ollama 等）
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        time_out: int | None = None,
        retry_config: RetryConfig | None = None,
        **kwargs,
    ):
        """
        初始化LLM客户端

        参数优先级：传入参数 > 环境变量

        Args:
            model: 模型名称，默认从 LLM_MODEL_ID 读取
            api_key: API密钥，默认从 LLM_API_KEY 读取
            base_url: 服务地址，默认从 LLM_BASE_URL 读取
            temperature: 温度参数，默认0.7
            max_tokens: 最大token数
            timeout: 超时时间（秒），默认从 LLM_TIMEOUT 读取，默认60秒
        """
        self.model = model or os.getenv("LLM_MODEL_ID")
        self.api_key = api_key or os.getenv("LLM_API_KEY")
        self.base_url = base_url or os.getenv("LLM_BASE_URL")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.time_out = time_out or int(os.getenv("LLM_TIMEOUT", "60"))
        self.kwargs = kwargs
        self.retry_config = retry_config or RetryConfig()

        # 验证必要参数
        if not self.model:
            raise HelloAgentsException("必须提供模型名称（model参数或LLM_MODEL_ID环境变量）")
        if not self.api_key:
            raise HelloAgentsException("必须提供API密钥（api_key参数或LLM_API_KEY环境变量）")
        if not self.base_url:
            raise HelloAgentsException("必须提供服务地址（base_url参数或LLM_BASE_URL环境变量）")

        self._adapter: BaseLLMAdapter = OpenAIAdapter(
            api_key=self.api_key, base_url=self.base_url, timeout=self.time_out, model=self.model
        )

    def _call_kwargs(self, kwargs: dict, tool_choice: str | dict | None = None) -> dict:
        """合并一次调用的参数：温度取客户端默认，max_tokens 非空才下发，其余透传。"""
        call_kwargs = {"temperature": kwargs.pop("temperature", self.temperature)}
        if tool_choice is not None:
            call_kwargs["tool_choice"] = tool_choice
        if self.max_tokens:
            call_kwargs["max_tokens"] = kwargs.pop("max_tokens", self.max_tokens)
        call_kwargs.update(kwargs)
        return call_kwargs

    def invoke(self, messages: list[dict[str, str]], **kwargs) -> LLMResponse:
        """
        非流式调用LLM，返回完整响应对象。

        Args:
            messages: 消息列表
            **kwargs: 其他参数（temperature, max_tokens等）

        Returns:
            LLMResponse: 包含内容、统计信息、推理过程（thinking model）的响应对象

        Example:
            response = llm.invoke([{"role": "user", "content": "你好"}])
            print(response.content)  # 回复内容
            print(response.usage)    # token使用量
            print(response.latency_ms)  # 耗时
            if response.reasoning_content:  # thinking model的推理过程
                print(response.reasoning_content)
        """

        return self._retry_with_back_off(
            self._adapter.invoke, messages, **self._call_kwargs(kwargs)
        )

    def invoke_with_tools(
        self, messages: list[dict], tools: list[dict], tool_choice: str | dict = "auto", **kwargs
    ) -> LLMToolResponse:
        """
        调用 LLM 并支持工具调用（Function Calling）

        这是支持 OpenAI Function Calling 的核心方法，用于结构化工具调用。

        Args:
            messages: 消息列表，格式为 [{"role": "user", "content": "..."}]
            tools: 工具 schema 列表，格式为 OpenAI Function Calling 规范
            tool_choice: 工具选择策略
                - "auto": 让模型自动决定是否调用工具（默认）
                - "none": 强制不调用工具
                - "required": 强制调用工具
                - {"type": "function", "function": {"name": "tool_name"}}: 强制调用指定工具
            **kwargs: 其他参数（temperature, max_tokens 等）

        Returns:
            统一的工具调用响应对象 (LLMToolResponse)

        Raises:
            HelloAgentsException: 当 LLM 调用失败时
        """
        return self._retry_with_back_off(
            self._adapter.invoke_with_tools,
            messages,
            tools,
            **self._call_kwargs(kwargs, tool_choice),
        )

    def stream_invoke_with_tools(
        self, messages: list[dict], tools: list[dict], tool_choice: str | dict = "auto", **kwargs
    ) -> Iterator["LLMStreamChunk"]:
        """
        流式调用 LLM 并支持工具调用（Function Calling）

        以 LLMStreamChunk 切片流式返回：
        - THINKING: 思考过程增量
        - CONTENT:  正文增量
        - TOOL_CALL: 工具调用增量
        - DONE:     一轮结束（完整 tool_calls / usage / 累计 reasoning）

        Args:
            messages: 消息列表
            tools: 工具 schema 列表
            tool_choice: 工具选择策略（"auto"/"none"/"required"/指定工具）
            **kwargs: 其他参数（temperature, max_tokens 等）

        Yields:
            LLMStreamChunk

        """
        yield from self._adapter.stream_invoke_with_tools(
            messages, tools, **self._call_kwargs(kwargs, tool_choice)
        )

    def _retry_with_back_off(self, fn, *args, **kwargs):
        cfg = self.retry_config
        for attempt in range(cfg.max_retries + 1):
            try:
                return fn(*args, **kwargs)
            except LLMException as e:
                if not e.retryable:
                    raise
                if attempt == cfg.max_retries:
                    raise
                if e.retry_after is not None:
                    delay = min(e.retry_after, cfg.max_delay)
                else:
                    delay = min(
                        cfg.base_delay * (cfg.backoff_factor**attempt),
                        cfg.max_delay,
                    )
                    if cfg.jitter:
                        delay *= 0.5 + random.random() * 0.5
                print(
                    f"↻ LLM 调用失败 ({e.error_code})，第 {attempt + 1}/{cfg.max_retries} 次重试，等待 {delay:.1f}s..."  # noqa: E501
                )
                time.sleep(delay)
            except Exception:
                raise
