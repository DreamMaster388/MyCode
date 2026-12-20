import os
import random
import time
from collections.abc import Iterator

from .exceptions import HelloAgentsException, LLMException
from .llm_adapters import BaseLLMAdapter, OpenAIAdapter
from .llm_error import RetryConfig
from .llm_response import LLMResponse, LLMStreamChunk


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

    def _call_kwargs(self) -> dict:
        """合并一次调用的参数：温度取客户端默认，max_tokens 非空才下发，其余透传。"""
        call_kwargs = {"temperature": self.temperature}
        if self.max_tokens:
            call_kwargs["max_tokens"] = self.max_tokens
        return call_kwargs

    def invoke(
        self,
        messages: list[dict[str, str]],
        tools: list[dict] | None = None,
        tool_choice: str | dict = "auto",
        **kwargs,
    ) -> LLMResponse:
        """
        非流式调用LLM，返回完整响应对象。

        Args:
            messages: 消息列表
            tools: 工具 schema 列表；为 None 或空列表时不启用工具调用
            tool_choice: 工具选择策略，仅在有工具时生效
            **kwargs: 其他参数（temperature, max_tokens等）

        Returns:
            LLMResponse: 包含内容、统计信息、推理过程（thinking model）的响应对象
        """

        return self._retry_with_back_off(
            self._adapter.invoke,
            messages,
            **self._tools_kwargs(tools, tool_choice, self._call_kwargs() | kwargs),
        )

    @staticmethod
    def _tools_kwargs(
        tools: list[dict] | None, tool_choice: str | dict, call_kwargs: dict
    ) -> dict:
        """有工具时带上 tools 与 tool_choice，否则两者都不下发。"""
        if tools:
            call_kwargs["tools"] = tools
            call_kwargs["tool_choice"] = tool_choice
        return call_kwargs

    def stream(
        self,
        messages: list[dict[str, str]],
        tools: list[dict] | None = None,
        tool_choice: str | dict = "auto",
        **kwargs,
    ) -> Iterator[LLMStreamChunk]:
        """
        流式调用 LLM

        以 LLMStreamChunk 切片流式返回：
        - THINKING: 思考过程增量（text）
        - CONTENT:  正文增量（text）
        - DONE:     一轮结束，result 为完整模型调用结果（LLMResponse）

        Args:
            messages: 消息列表
            tools: 工具 schema 列表；为 None 或空列表时不启用工具调用
            tool_choice: 工具选择策略，仅在有工具时生效
            **kwargs: 其他参数（temperature, max_tokens 等）

        Yields:
            LLMStreamChunk

        """
        args = self._call_kwargs() | kwargs
        yield from self._adapter.stream(
            messages, **self._tools_kwargs(tools, tool_choice, args)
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
