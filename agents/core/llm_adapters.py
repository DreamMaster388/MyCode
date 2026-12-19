"""LLM 适配器：OpenAI 兼容接口（DeepSeek、Qwen、Kimi、智谱、Ollama 等）。"""

import os
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any

from openai import APIStatusError

from .exceptions import (
    LLMAuthException,
    LLMContentFilteredException,
    LLMContextExceededException,
    LLMException,
    LLMRateLimitException,
    LLMServerException,
    LLMTimeoutException,
)
from .llm_error import LLMErrorCode
from .llm_response import (
    LLMResponse,
    LLMStreamChunk,
    LLMStreamChunkType,
    LLMToolResponse,
    ToolCall,
)


def _parse_usage(raw: Any) -> dict[str, Any]:
    """把各家 SDK 的 usage 统一成扁平字段：保留旧键，补输入/输出/缓存命中。

    缓存命中优先取 DeepSeek 的 prompt_cache_hit_tokens，回退 OpenAI 兼容格式的
    prompt_tokens_details.cached_tokens；两者都缺时记 0 并用 cache_hit_available
    标记不可用（调用方据此区分"命中 0"与"字段缺失"）。raw 为空返回 {}。
    """
    if not raw:
        return {}

    def _field(obj: Any, name: str) -> Any:
        if obj is None:
            return None
        if isinstance(obj, dict):
            return obj.get(name)
        return getattr(obj, name, None)

    prompt = _field(raw, "prompt_tokens")
    completion = _field(raw, "completion_tokens")
    total = _field(raw, "total_tokens")
    prompt_i = prompt if isinstance(prompt, int) else 0
    completion_i = completion if isinstance(completion, int) else 0
    total_i = total if isinstance(total, int) else prompt_i + completion_i

    cache_hit = _field(raw, "prompt_cache_hit_tokens")
    if not isinstance(cache_hit, int):
        cached = _field(_field(raw, "prompt_tokens_details"), "cached_tokens")
        cache_hit = cached if isinstance(cached, int) else None

    return {
        "prompt_tokens": prompt_i,
        "completion_tokens": completion_i,
        "total_tokens": total_i,
        "input_tokens": prompt_i,
        "output_tokens": completion_i,
        "cache_hit_tokens": cache_hit if cache_hit is not None else 0,
        "cache_hit_available": cache_hit is not None,
    }


class BaseLLMAdapter(ABC):
    """LLM适配器基类"""

    def __init__(self, api_key: str, base_url: str, timeout: int, model: str):
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.model = model
        self._client = None

    @abstractmethod
    def create_client(self) -> Any:
        """创建客户端实例"""
        pass

    @abstractmethod
    def invoke(self, messages: list[dict], **kwargs) -> LLMResponse:
        """非流式调用"""
        # invoke 一次性返回完整结果，包括content+tool_calls+usage统计+耗时等元数据，消费者一次性拿到完整结果  # noqa: E501

    @abstractmethod
    def invoke_with_tools(
        self, messages: list[dict], tools: list[dict], **kwargs
    ) -> LLMToolResponse:
        """工具调用（Function Calling）"""
        pass

    def stream_invoke_with_tools(
        self, messages: list[dict], tools: list[dict], **kwargs
    ) -> Iterable[LLMStreamChunk]:
        """流式调用并支持工具调用（Function Calling），子类应实现"""
        raise NotImplementedError

    def _map_error(self, e: Exception) -> LLMException:
        """将 SDK 异常映射为统一 LLMException（子类可覆盖）"""
        return LLMException(str(e), LLMErrorCode.UNKNOWN_ERROR, cause=e)


_OPENCODE_GO_MARKER = "opencode.ai/inference/go"


def _opencode_go_headers(base_url: str) -> dict[str, str]:
    if _OPENCODE_GO_MARKER not in (base_url or "").lower():
        return {}
    return {
        "x-opencode-session": os.getenv("OPENCODE_SESSION_ID") or uuid.uuid4().hex,
        "User-Agent": os.getenv("LLM_USER_AGENT", "mycode-agent/1.0"),
    }


class OpenAIAdapter(BaseLLMAdapter):
    """OpenAI兼容接口适配器（默认）

    支持：
    - OpenAI官方API
    - 所有OpenAI兼容接口（DeepSeek、Qwen、Kimi、智谱等）
    - Thinking Models（o1、deepseek-reasoner等）
    """

    def __init__(self, api_key: str, base_url: str, timeout: int, model: str):
        super().__init__(api_key, base_url, timeout, model)
        self._default_headers = _opencode_go_headers(base_url)

    def create_client(self) -> Any:
        """创建openai客户端"""
        from openai import OpenAI

        return OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.timeout,
            default_headers=self._default_headers or None,
        )

    def invoke(self, messages: list[dict], **kwargs) -> LLMResponse:
        """非流式调用"""
        if not self._client:
            self._client = self.create_client()

        start_time = time.time()

        try:
            response = self._client.chat.completions.create(
                model=self.model, messages=messages, **kwargs
            )

            latency_ms = int((time.time() - start_time) * 1000)

            # 提取内容和推理过程：思考能力按响应字段判定，不看模型名。
            choice = response.choices[0]
            content = choice.message.content or ""
            reasoning_content = getattr(choice.message, "reasoning_content", None)
            if reasoning_content is None:
                reasoning_content = getattr(choice, "reasoning_content", None)

            # 提取Usage信息
            usage = _parse_usage(getattr(response, "usage", None))

            return LLMResponse(
                content=content,
                model=self.model,
                usage=usage,
                latency_ms=latency_ms,
                reasoning_content=reasoning_content,
            )

        except LLMException:
            raise  # 已经是统一异常，直接透传
        except Exception as e:
            raise self._map_error(e)

    def invoke_with_tools(
        self, messages: list[dict], tools: list[dict], tool_choice: str | dict = "auto", **kwargs
    ) -> LLMToolResponse:
        """工具调用(Function Calling)"""
        if not self._client:
            self._client = self.create_client()

        start_time = time.time()
        try:
            response = self._client.chat.completions.create(
                model=self.model, messages=messages, tools=tools, tool_choice=tool_choice, **kwargs
            )

            latency_ms = int((time.time() - start_time) * 1000)
            message = response.choices[0].message

            tool_calls = []

            if message.tool_calls:
                for tc in message.tool_calls:
                    tool_calls.append(
                        ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments)
                    )
            usage = {}
            if response.usage:
                usage = _parse_usage(response.usage)

            reasoning_content = getattr(message, "reasoning_content", None)
            if reasoning_content is None:
                reasoning_content = getattr(response.choices[0], "reasoning_content", None)

            return LLMToolResponse(
                content=message.content,
                tool_calls=tool_calls,
                model=response.model,
                usage=usage,
                latency_ms=latency_ms,
                reasoning_content=reasoning_content,
                finish_reason=getattr(response.choices[0], "finish_reason", None),
            )
        except LLMException:
            raise  # 已经是统一异常，直接透传
        except Exception as e:
            raise self._map_error(e)

    def stream_invoke_with_tools(
        self, messages: list[dict], tools: list[dict], tool_choice: str | dict = "auto", **kwargs
    ) -> Iterable[LLMStreamChunk]:
        """流式调用并支持工具调用（Function Calling）

        以 LLMStreamChunk 切片流式返回：
        - THINKING: 思考过程增量
        - CONTENT:  正文增量
        - DONE:     一轮结束，result 为完整模型调用结果（LLMToolResponse）

        非 DONE 切片只承载增量正文与思考；tool_calls / usage / 累计 reasoning /
        finish_reason / latency_ms 全部在 DONE 的 result 里。
        """
        if not self._client:
            self._client = self.create_client()

        start_time = time.time()
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                stream=True,
                **kwargs,
            )

            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_index: dict[int, dict[str, str]] = {}  # index -> {id, name, arguments}
            usage: dict[str, int] = {}
            finish_reason: str | None = None
            response_model = self.model

            for chunk in response:
                choices = getattr(chunk, "choices", None)
                if choices:
                    delta = getattr(choices[0], "delta", None)
                    fc = getattr(choices[0], "finish_reason", None)
                    if fc:
                        finish_reason = fc
                    if delta is not None:
                        # 思考过程：有 reasoning_content 就当思考，不看模型名
                        thinking = getattr(delta, "reasoning_content", None)
                        if thinking:
                            reasoning_parts.append(thinking)
                            yield LLMStreamChunk(type=LLMStreamChunkType.THINKING, text=thinking)
                        # 正文
                        content = getattr(delta, "content", None)
                        if content:
                            content_parts.append(content)
                            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text=content)
                        # 工具调用（OpenAI 流式按 index 分段拼接，只在 DONE 汇总）
                        tool_calls = getattr(delta, "tool_calls", None)
                        if tool_calls:
                            for tc in tool_calls:
                                slot = tool_index.setdefault(
                                    tc.index, {"id": "", "name": "", "arguments": ""}
                                )
                                if tc.id:
                                    slot["id"] = tc.id
                                if tc.function:
                                    if tc.function.name:
                                        slot["name"] = tc.function.name
                                    if tc.function.arguments:
                                        slot["arguments"] += tc.function.arguments
                # usage 一般在最后 chunk 携带
                if hasattr(chunk, "usage") and chunk.usage:
                    usage = _parse_usage(chunk.usage)
                if getattr(chunk, "model", None):
                    response_model = chunk.model

            final_tool_calls = [
                ToolCall(id=s["id"], name=s["name"], arguments=s["arguments"])
                for _, s in sorted(tool_index.items())
            ]
            latency_ms = int((time.time() - start_time) * 1000)
            content = "".join(content_parts)
            reasoning_content = "".join(reasoning_parts) if reasoning_parts else None

            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                result=LLMToolResponse(
                    content=content,
                    tool_calls=final_tool_calls,
                    model=response_model,
                    usage=usage,
                    latency_ms=latency_ms,
                    reasoning_content=reasoning_content,
                    finish_reason=finish_reason,
                ),
            )

        except LLMException:
            raise  # 已经是统一异常，直接透传
        except Exception as e:
            raise self._map_error(e)

    def _map_error(self, e: Exception) -> LLMException:
        """将 OpenAI SDK 异常映射为统一 LLMException"""
        from openai import (
            APIConnectionError,
            APIResponseValidationError,
            APIStatusError,
            APITimeoutError,
            AuthenticationError,
            ContentFilterFinishReasonError,
            LengthFinishReasonError,
            PermissionDeniedError,
            RateLimitError,
        )

        retry_after = self._extract_retry_after(e)

        # ── 超时（可重试） ──
        if isinstance(e, APITimeoutError):
            return LLMTimeoutException(
                str(e), LLMErrorCode.TIMEOUT_READ, retry_after=retry_after, cause=e
            )

        # ── 连接错误（可重试） ──
        if isinstance(e, APIConnectionError):
            return LLMException(
                str(e), LLMErrorCode.NETWORK_ERROR, retry_after=retry_after, cause=e
            )

        # ── 认证（不可重试） ──
        if isinstance(e, AuthenticationError):
            return LLMAuthException(
                str(e), LLMErrorCode.AUTH_INVALID_KEY, retry_after=retry_after, cause=e
            )

        # ── 权限（不可重试） ──
        if isinstance(e, PermissionDeniedError):
            return LLMAuthException(
                str(e), LLMErrorCode.AUTH_INSUFFICIENT, retry_after=retry_after, cause=e
            )

        # ── 限流（可重试） ──
        if isinstance(e, RateLimitError):
            return LLMRateLimitException(
                str(e), LLMErrorCode.RATE_LIMITED, retry_after=retry_after, cause=e
            )

        # ── 内容审核拦截（不可重试） ──
        if isinstance(e, ContentFilterFinishReasonError):
            return LLMContentFilteredException(str(e), LLMErrorCode.CONTENT_FILTERED, cause=e)

        # ── Context 超长（不可重试） ──
        if isinstance(e, LengthFinishReasonError):
            return LLMContextExceededException(
                str(e), LLMErrorCode.CONTEXT_LENGTH_EXCEEDED, cause=e
            )

        # ── 响应校验失败（不可重试） ──
        if isinstance(e, APIResponseValidationError):
            return LLMException(
                str(e), LLMErrorCode.RESPONSE_VALIDATION, retry_after=retry_after, cause=e
            )

        # ── 4xx/5xx 带状态码 ──
        if isinstance(e, APIStatusError):
            return self._map_status_error(e, retry_after)

        # ── 兜底 ──
        return LLMException(str(e), LLMErrorCode.UNKNOWN_ERROR, cause=e)

    def _map_status_error(self, e: "APIStatusError", retry_after: int | None) -> LLMException:
        """精确映射 4xx/5xx 状态码错误"""
        from openai import InternalServerError, NotFoundError

        # 5xx
        if isinstance(e, InternalServerError):
            return LLMServerException(
                str(e), LLMErrorCode.SERVER_ERROR, retry_after=retry_after, cause=e
            )

        # 404 — 判断是否与模型相关
        if isinstance(e, NotFoundError):
            # 尝试从响应 body 中提取 error code
            if self._is_model_error(e):
                return LLMException(
                    str(e), LLMErrorCode.MODEL_NOT_FOUND, retry_after=retry_after, cause=e
                )
            return LLMException(
                str(e), LLMErrorCode.INVALID_MODEL, retry_after=retry_after, cause=e
            )

        # 400 (BadRequestError)、409 (ConflictError)、422 (UnprocessableEntityError) 等
        # 全部归为 INVALID_REQUEST — 都是客户端不可重试的请求错误
        return LLMException(str(e), LLMErrorCode.INVALID_REQUEST, retry_after=retry_after, cause=e)

    def _extract_retry_after(self, e: Exception) -> int | None:
        """从API响应中提取重试等待时间"""
        from openai import APIStatusError

        if not isinstance(e, APIStatusError):
            return None

        # 1. Retry-After 响应头（标准 HTTP，单位秒）
        retry_after = e.response.headers.get("Retry-After")
        if retry_after is not None:
            try:
                return int(retry_after)
            except (ValueError, TypeError):
                pass

        # 2. 响应体中的 retry_after 字段
        #    OpenAI 格式: {"error": {"code": "...", "model": "...", "retry_after": 10}}
        body = e.body
        if isinstance(body, dict):
            error_obj = body.get("error")
            if isinstance(error_obj, dict):
                ra = error_obj.get("retry_after")
                if ra is not None:
                    try:
                        return int(ra)
                    except (ValueError, TypeError):
                        pass

            ra = body.get("retry_after")
            if ra is not None:
                try:
                    return int(ra)
                except (ValueError, TypeError):
                    pass

        return None

    def _is_model_error(self, e: "APIStatusError") -> bool:
        """判断 404 是否与模型相关"""
        body = e.body
        if not isinstance(body, dict):
            return False
        error_obj = body.get("error")
        if not isinstance(error_obj, dict):
            return False
        code = error_obj.get("code", "")
        if isinstance(code, str):
            return "model" in code.lower()
        return False
