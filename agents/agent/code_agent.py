import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Optional

from ..context.usage import ContextUsageTracker
from ..core.agent import Agent
from ..core.app_config import Config
from ..core.llm import HelloAgentsLLM
from ..core.llm_response import LLMStreamChunkType, ToolCall
from ..core.message import Message
from ..core.streaming import StreamEvent, StreamEventType

DEFAULT_CODEC_SYSTEM_PROMPT = (
    "You are a coding assistant operating in the user's local working directory. "
    "Accomplish tasks by calling tools. Prefer the dedicated tools (Read/Write/Edit/Grep/Glob) "
    "for files; use Bash only to run build/test/lint/install commands or inspect the environment. "
    "Always read relevant files before editing; never guess code. Keep responses concise: state "
    "conclusions directly and include only the necessary code snippets."
)


if TYPE_CHECKING:
    from ..context.builder import ContextBuildResult
    from ..tools.registry import ToolRegistry


class CodeAgent(Agent):
    def __init__(
        self,
        name: str,
        llm: HelloAgentsLLM,
        system_prompt: str | None = None,
        config: Config | None = None,
        tool_registry: Optional["ToolRegistry"] = None,
        max_steps: int = 25,
        max_run_tokens: int = 0,
    ):
        """初始化CodeAgent
        Args:
            name: Agent 名称。
            llm: HelloAgentsLLM 实例。
            tool_registry: 工具注册表（可选）。
            system_prompt: 系统提示词（默认使用 DEFAULT_CODEC_SYSTEM_PROMPT)。
            config: 配置对象（可选）。
            max_steps: 最大交互步数，默认 25。
            max_run_tokens: 单次 run 的 token 预算,0 表示不限（默认 0)。
        """

        super().__init__(
            name,
            llm,
            system_prompt or DEFAULT_CODEC_SYSTEM_PROMPT,
            config,
            tool_registry=tool_registry,
        )
        self.max_steps = max_steps
        self.max_run_tokens = max_run_tokens
        self._run_index = 0
        self._usage_tracker = ContextUsageTracker()

    # ------------- 主循环 -------------
    def run(self, input_text: str, **kwargs) -> str:
        """运行 CodeAgent（非流式兼容入口，内部消费 stream_run）"""
        final_text = ""
        for ev in self.stream_run(input_text, **kwargs):
            if ev.type == StreamEventType.AGENT_FINISH:
                final_text = ev.data.get("final_text", "")
        return final_text

    def stream_run(self, input_text: str, **kwargs) -> Iterator[StreamEvent]:
        """流式运行 CodeAgent agentic 循环

        Yields:
            StreamEvent:
            - THINKING:   思考过程增量
            - LLM_CHUNK:  正文增量
            - AGENT_FINISH: 最终结果（data.final_text / data.status）
        """

        from datetime import datetime

        self._run_index += 1
        run_index = self._run_index
        session_started = datetime.now()
        self._usage_tracker = ContextUsageTracker()

        schemas = self._build_tool_schemas()

        # 同步来源记录：用户输入是本次运行的第一条消息（id 最前）
        self._record_llm_message({"role": "user", "content": input_text})

        final_text = ""
        status = "success"
        step = 0
        tokens_used = 0
        input_tokens = 0
        output_tokens = 0
        cached_tokens = 0
        cache_available = True
        usage_rounds = 0

        def _absorb(u: dict[str, Any] | None) -> None:
            """把一次真实模型调用的 usage 计入本次 run 的总量与缓存可用性。

            空 dict 表示调用发生了但供应商没回 usage：token 记 0、缓存置不可用。
            None 表示没有发生真实调用（如收尾通道全部失败），直接跳过。
            """
            nonlocal tokens_used, input_tokens, output_tokens, cached_tokens
            nonlocal cache_available, usage_rounds
            if u is None:
                return
            if not u:
                cache_available = False
                return
            usage_rounds += 1
            tokens_used += u.get("total_tokens", 0) or 0
            input_tokens += u.get("input_tokens", 0) or 0
            output_tokens += u.get("output_tokens", 0) or 0
            cached_tokens += u.get("cache_hit_tokens", 0) or 0
            if not u.get("cache_hit_available", False):
                cache_available = False

        def _consume_summary(outcome, summary_step: int) -> None:
            """消费构建结果里的摘要结果：记账并写 trace。"""
            if outcome is None:
                return
            _absorb(outcome.usage)
            self._usage_tracker.record_summary_call(outcome.usage)
            self._log(
                "summary",
                {
                    "mode": outcome.mode,
                    "degraded": outcome.degraded,
                    "error": outcome.error,
                    "usage": outcome.usage,
                    "latency_ms": outcome.latency_ms,
                    "content": outcome.message.content,
                },
                step=summary_step,
                run=run_index,
            )

        # ------------ 运行循环 -------------
        while step < self.max_steps:
            step += 1

            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            final_calls: list[ToolCall] = []
            usage = {}

            # 1) 调用 LLM（Function Calling）：上下文每次由 builder 构建
            try:
                built = self.context_builder.build(self.system_prompt)
                request_messages = built.messages
                self._usage_tracker.begin_request(request_messages, built.labels, schemas)
                _consume_summary(built.summary, step)
                for chunk in self.llm.stream_invoke_with_tools(
                    messages=request_messages, tools=schemas, tool_choice="auto", **kwargs
                ):
                    if chunk.type == LLMStreamChunkType.THINKING:
                        reasoning_parts.append(chunk.text)
                        yield StreamEvent.create(
                            StreamEventType.THINKING,
                            self.name,
                            text=chunk.text,
                            step=step,
                        )
                    elif chunk.type == LLMStreamChunkType.CONTENT:
                        content_parts.append(chunk.text)
                        yield StreamEvent.create(
                            StreamEventType.LLM_CHUNK,
                            self.name,
                            text=chunk.text,
                            step=step,
                        )
                    elif chunk.type == LLMStreamChunkType.DONE:
                        final_calls = chunk.tool_calls or []
                        usage = chunk.usage or {}
            except Exception as e:
                self._usage_tracker.abort_request()
                final_text = f"[出错] LLM 调用失败：{e}"
                status = "error"
                yield StreamEvent.create(
                    StreamEventType.ERROR,
                    self.name,
                    text=final_text,
                    step=step,
                )
                break

            content = "".join(content_parts)
            reasoning_content = "".join(reasoning_parts)
            _absorb(usage)

            # 计量：模型成功返回后，用其精确输入 token 校准历史计量基线。
            # 此刻历史即本次请求回放的历史 + 当前用户输入（system 提示词不在历史中，
            # 因此 prompt_tokens 是略偏保守的上界）
            prompt_tokens = (usage or {}).get("prompt_tokens")
            if isinstance(prompt_tokens, int) and prompt_tokens > 0:
                self.context_builder.record_prompt_tokens(built, prompt_tokens)
                self._usage_tracker.commit_request(prompt_tokens)
            else:
                self._usage_tracker.commit_request(None)
            for tool_call in final_calls:
                self._usage_tracker.count_tool_call(tool_call.name)

            self._log(
                "model_output",
                {
                    "content": content,
                    "tool_calls": len(final_calls) if final_calls else 0,
                    "usage": usage or {},
                    "reasoning_content": reasoning_content,
                },
                step=step,
                run=run_index,
            )

            # 2) 自然终止: 没有工具调用，模型输出就是最终答案
            if not final_calls:
                final_text = content or "抱歉, 我无法完成该任务"
                status = "success"
                break

            # 3) 把助手消息同步进历史（下一次请求由 builder 带出）
            assistant_msg = self._assistant_msg(content, final_calls)
            self._record_llm_message(assistant_msg)

            # 4) 顺序执行工具并回填 tool 消息
            for tc in final_calls:
                tool_call_id = tc.id
                tool_name = tc.name
                try:
                    arg = json.loads(tc.arguments)
                except Exception as e:
                    arg = {}
                    result = f"[出错] 工具参数格式错误: {e}"
                    yield StreamEvent.create(
                        StreamEventType.TOOL_CALL_START,
                        self.name,
                        tool_call_id=tool_call_id,
                        tool_name=tool_name,
                        args=arg,
                        step=step,
                    )
                    self._log(
                        "tool_call",
                        {"tool_name": tool_name, "tool_call_id": tool_call_id, "args": arg},
                        step=step,
                        run=run_index,
                    )
                    self._log(
                        "tool_result",
                        {"tool_name": tool_name, "tool_call_id": tool_call_id, "result": result},
                        step=step,
                        run=run_index,
                    )
                    yield StreamEvent.create(
                        StreamEventType.TOOL_CALL_FINISH,
                        self.name,
                        tool_call_id=tool_call_id,
                        tool_name=tool_name,
                        result=result,
                        step=step,
                    )
                    self._record_llm_message(
                        {"role": "tool", "tool_call_id": tool_call_id, "content": result}
                    )
                    continue

                yield StreamEvent.create(
                    StreamEventType.TOOL_CALL_START,
                    self.name,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    args=arg,
                    step=step,
                )
                self._log(
                    "tool_call",
                    {"tool_name": tool_name, "tool_call_id": tool_call_id, "args": arg},
                    step=step,
                    run=run_index,
                )
                result = self._execute_tool_call(tool_name, arg)
                yield StreamEvent.create(
                    StreamEventType.TOOL_CALL_FINISH,
                    self.name,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    result=result,
                    step=step,
                )
                self._log(
                    "tool_result",
                    {"tool_name": tool_name, "tool_call_id": tool_call_id, "result": result},
                    step=step,
                    run=run_index,
                )
                self._record_llm_message(
                    {"role": "tool", "tool_call_id": tool_call_id, "content": result}
                )

            # 5) token 预算检查（步数上限由 while 条件处理）
            if self._budget_exhausted(tokens_used):
                final_text, conclude_usage, conclude_summary = self._conclude(
                    schemas, step, run_index, **kwargs
                )
                _absorb(conclude_usage)
                _consume_summary(conclude_summary.summary, step + 1)
                status = "budget"
                break
        else:
            # while 未 break，达到最大步数
            final_text, conclude_usage, conclude_summary = self._conclude(
                schemas, step, run_index, **kwargs
            )
            _absorb(conclude_usage)
            _consume_summary(conclude_summary.summary, step + 1)
            status = "max_steps"

        # ------------ 运行结束 -------------
        # 保存到历史：final_text 是本次运行的最后一条消息（id 最后）
        self._record_llm_message({"role": "assistant", "content": final_text})
        self._session_metadata["context_usage"] = self._usage_tracker.to_dict()
        self._session_metadata["total_steps"] = step
        self._session_metadata["total_tokens"] = tokens_used
        self._session_metadata["input_tokens"] = input_tokens
        self._session_metadata["output_tokens"] = output_tokens
        self._session_metadata["cached_tokens"] = cached_tokens
        # 没有任何一轮带 usage（或某一轮缺缓存字段）都视为不可用，避免把"没采到"误读成"命中 0"。
        self._session_metadata["cache_hit_available"] = bool(cache_available and usage_rounds > 0)
        self._session_metadata["duration_seconds"] = (
            datetime.now() - session_started
        ).total_seconds()

        self._log(
            "session_end",
            {
                "duration": (datetime.now() - session_started).total_seconds(),
                "total_steps": step,
                "total_tokens": tokens_used,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cached_tokens": cached_tokens,
                "status": status,
            },
            step=step,
            run=run_index,
        )

        yield StreamEvent.create(
            StreamEventType.AGENT_FINISH,
            self.name,
            final_text=final_text,
            status=status,
            step=step,
        )

    # -------------------- 终止兜底（修复残渣 bug） --------------------
    _CONCLUDE_INSTRUCTION = (
        "本轮为最终收尾——可用步数已用尽。请你基于以上全部信息，"
        "用简洁中文给出最终结论或下一步建议。务必只输出普通文本，"
        "不要输出任何工具调用语法（如 <tool_calls>），也不要试图继续调用工具。"
    )

    def _conclude(
        self, schemas, step, run_index, **kwargs
    ) -> "tuple[str, dict[str, Any] | None, ContextBuildResult]":
        """在预算耗尽或达到最大步数时，收敛为纯文本最终结论。

        三层防线：
        1. 追加收尾指令（语义约束：告诉模型"为何收尾、收成什么样"）。
        2. 主通道 invoke_with_tools(tool_choice="none")：仍带工具，但结构性禁止
           本次产出 tool_calls，逼出纯文本。
        3. 降级 invoke：无工具/不支持 none 时用普通调用（收尾指令仍在）。

        绝不返回消息列表或原始调用段，最终兜底为确定性提示。
        返回 (文本, usage, 本次构建结果)：收尾调用是真实花费，调用方需把 usage
        计入本次 run 的总量，并按原顺序消费构建结果里的摘要结果；主/降级通道都
        失败、没有真实调用时 usage 为 None（不参与记账）。
        """
        # 上下文仍由 builder 构建，收尾指令只是本次请求的临时尾巴（不入历史）
        built = self.context_builder.build(
            self.system_prompt,
            extra_messages=[{"role": "user", "content": self._CONCLUDE_INSTRUCTION}],
        )
        final_messages = built.messages
        labels = built.labels

        def _commit(resp) -> dict[str, Any]:
            usage = resp.usage or {}
            prompt_tokens = usage.get("prompt_tokens")
            self._usage_tracker.commit_request(
                prompt_tokens if isinstance(prompt_tokens, int) else None
            )
            return usage

        # 主通道：保留工具但强制 tool_choice="none"
        if schemas:
            self._usage_tracker.begin_request(final_messages, labels, schemas)
            try:
                resp = self.llm.invoke_with_tools(
                    messages=final_messages, tools=schemas, tool_choice="none", **kwargs
                )
                text = (resp.content or "").strip()
                if text:
                    usage = _commit(resp)
                    self._log(
                        "model_output",
                        {
                            "content": text,
                            "tool_calls": 0,
                            "usage": usage,
                        },
                        step=step + 1,
                        run=run_index,
                    )
                    return text, usage, built
            except Exception:
                pass

        # 降级：无工具/不支持 none 时用普通 invoke
        self._usage_tracker.begin_request(final_messages, labels, None)
        try:
            resp = self.llm.invoke(final_messages, **kwargs)
            text = (resp.content or "").strip()
            if text:
                usage = _commit(resp)
                self._log(
                    "model_output",
                    {
                        "content": text,
                        "tool_calls": 0,
                        "usage": usage,
                    },
                    step=step + 1,
                    run=run_index,
                )
                return text, usage, built
        except Exception:
            pass

        # 确定性兜底（主/降级通道都失败，没有真实调用，不产生 usage）
        self._usage_tracker.abort_request()
        fallback = f"[已达到最大步数 max_steps={self.max_steps}，请告诉我是否继续。]"
        return fallback, None, built

    # -------------------- 预算辅助 --------------------

    def _budget_exhausted(self, tokens_used: int) -> bool:
        if self.max_run_tokens > 0 and tokens_used >= self.max_run_tokens:
            return True
        return False

    # -------------------- 消息构造 --------------------
    @staticmethod
    def _assistant_msg(content: str, tool_calls: list[ToolCall]) -> dict[str, Any]:
        """构建助手消息"""
        return {
            "role": "assistant",
            "content": content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.arguments},
                }
                for tc in tool_calls
            ],
        }

    def _record_llm_message(self, message: dict[str, Any]) -> Message:
        """把一条"发给大模型的消息"同步写入历史（按顺序分配 id）

        注意：system 提示词属于 Agent 静态配置，不写入历史。
        """
        recorded = Message.from_llm_dict(message)
        self.add_message(recorded)
        return recorded

    # -------------------- 可观测性 --------------------
    def _log(
        self, event: str, payload: dict[str, Any], step: int | None = None, run: int | None = None
    ) -> None:
        """记录日志"""
        if not self.trace_logger:
            return

        if run is not None:
            payload = dict(payload)
            payload.setdefault("run_index", run)

        self.trace_logger.log_event(event, payload, step=step)

    def finalize_trace(self) -> None:
        """进程结束时调用一次，写入 HTML footer 并关闭文件流。"""
        if self.trace_logger:
            self.trace_logger.finalize()
