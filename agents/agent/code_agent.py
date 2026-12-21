import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..context.attribution import attribute_input
from ..core.llm import HelloAgentsLLM
from ..core.llm_response import LLMResponse, LLMStreamChunkType, ToolCall
from ..core.message import Message
from ..tools.runtime import ToolRuntime
from .event import (
    AgentEvent,
    AgentFinished,
    ErrorOccurred,
    LLMDelta,
    LLMFinished,
    SummaryFinished,
    ToolCallFinished,
    ToolCallStarted,
)
from .run import RunResult, RunStatus
from .state import RunState

DEFAULT_CODEC_SYSTEM_PROMPT = (
    "You are a coding assistant operating in the user's local working directory. "
    "Accomplish tasks by calling tools. Prefer the dedicated tools (Read/Write/Edit/Grep/Glob) "
    "for files; use Bash only to run build/test/lint/install commands or inspect the environment. "
    "Always read relevant files before editing; never guess code. Keep responses concise: state "
    "conclusions directly and include only the necessary code snippets."
)


if TYPE_CHECKING:
    from ..context.builder import ContextBuilder, ContextBuildResult


class CodeAgent:
    def __init__(
        self,
        name: str,
        llm: HelloAgentsLLM,
        context_builder: "ContextBuilder",
        tool_runtime: "ToolRuntime | None" = None,
        listeners: "list[Callable[[AgentEvent], None]] | None" = None,
        system_prompt: str | None = None,
        max_steps: int = 25,
        max_run_tokens: int = 0,
    ):
        """初始化CodeAgent
        Args:
            name: Agent 名称。
            llm: HelloAgentsLLM 实例。
            context_builder: 调用方装配好的上下文构建器（历史从它的 history 取）。
            tool_runtime: 工具运行时（可选；不传等价于没有任何工具）。
            listeners: 运行事件监听者列表（缺省即无消费者）。
            system_prompt: 系统提示词（默认使用 DEFAULT_CODEC_SYSTEM_PROMPT)。
            max_steps: 最大交互步数，默认 25。
            max_run_tokens: 单次 run 的 token 预算,0 表示不限（默认 0)。
        """

        self.name = name
        self.llm = llm
        self.system_prompt = system_prompt or DEFAULT_CODEC_SYSTEM_PROMPT
        self.context_builder = context_builder
        self.tool_runtime = tool_runtime or ToolRuntime(None)
        self.listeners = list(listeners or [])
        self.max_steps = max_steps
        self.max_run_tokens = max_run_tokens
        self._run_index = 0

    # ------------- 主循环 -------------
    def run(self, input_text: str) -> RunResult:
        """运行 CodeAgent agentic 循环，运行事件逐个分发给监听者。"""
        from datetime import datetime

        self._run_index += 1
        run_index = self._run_index
        session_started = datetime.now()
        state = RunState()
        listeners = (state, *self.listeners)

        def emit(event: AgentEvent) -> None:
            for listener in listeners:
                listener(event)

        schemas = self.tool_runtime.tool_schemas()

        # 同步来源记录：用户输入是本次运行的第一条消息（id 最前）
        self._record_llm_message({"role": "user", "content": input_text})

        final_text = ""
        status = RunStatus.SUCCESS
        step = 0

        def _consume_summary(outcome, summary_step: int) -> None:
            """消费构建结果里的摘要结果：分发摘要事件。"""
            if outcome is None:
                return
            emit(
                SummaryFinished(
                    run_index=run_index,
                    step=summary_step,
                    timestamp=time.time(),
                    outcome=outcome,
                )
            )

        # ------------ 运行循环 -------------
        while step < self.max_steps:
            step += 1

            final_calls: list[ToolCall] = []
            round_usage: dict[str, Any] = {}
            content = ""
            reasoning_content: str | None = None
            response: LLMResponse | None = None

            # 1) 调用 LLM（Function Calling）：上下文每次由 builder 构建
            try:
                built = self.context_builder.build(self.system_prompt)
                request_messages = built.messages
                _consume_summary(built.summary, step)
                for chunk in self.llm.stream(
                    messages=request_messages, tools=schemas or None, tool_choice="auto"
                ):
                    if chunk.type == LLMStreamChunkType.THINKING:
                        emit(
                            LLMDelta(
                                run_index=run_index,
                                step=step,
                                timestamp=time.time(),
                                kind="thinking",
                                text=chunk.text,
                            )
                        )
                    elif chunk.type == LLMStreamChunkType.CONTENT:
                        emit(
                            LLMDelta(
                                run_index=run_index,
                                step=step,
                                timestamp=time.time(),
                                kind="content",
                                text=chunk.text,
                            )
                        )
                    elif chunk.type == LLMStreamChunkType.DONE:
                        result = chunk.result
                        if result is not None:
                            content = result.content or ""
                            reasoning_content = result.reasoning_content
                            final_calls = result.tool_calls or []
                            round_usage = result.usage or {}
                            response = result
            except Exception as e:
                final_text = f"[出错] LLM 调用失败：{e}"
                status = RunStatus.ERROR
                emit(
                    ErrorOccurred(
                        run_index=run_index,
                        step=step,
                        timestamp=time.time(),
                        message=final_text,
                    )
                )
                break

            # 计量：模型成功返回后，用其精确输入 token 校准历史计量基线。
            # 此刻历史即本次请求回放的历史 + 当前用户输入（system 提示词不在历史中，
            # 因此 prompt_tokens 是略偏保守的上界）
            prompt_tokens = (round_usage or {}).get("prompt_tokens")
            if isinstance(prompt_tokens, int) and prompt_tokens > 0:
                self.context_builder.record_prompt_tokens(built, prompt_tokens)

            if response is None:
                response = LLMResponse(
                    content=content,
                    model="",
                    tool_calls=final_calls,
                    usage=round_usage,
                    reasoning_content=reasoning_content,
                )

            attribution = attribute_input(
                built,
                schemas,
                prompt_tokens if isinstance(prompt_tokens, int) and prompt_tokens > 0 else None,
            )
            emit(
                LLMFinished(
                    run_index=run_index,
                    step=step,
                    timestamp=time.time(),
                    phase="main",
                    response=response,
                    attribution=attribution,
                )
            )

            # 2) 自然终止: 没有工具调用，模型输出就是最终答案
            if not final_calls:
                final_text = content or "抱歉, 我无法完成该任务"
                status = RunStatus.SUCCESS
                break

            # 3) 把助手消息同步进历史（下一次请求由 builder 带出）
            assistant_msg = self._assistant_msg(content, final_calls)
            self._record_llm_message(assistant_msg)

            # 4) 顺序执行工具并回填 tool 消息
            for tc in final_calls:
                tool_call_id = tc.id
                tool_name = tc.name

                emit(
                    ToolCallStarted(
                        run_index=run_index,
                        step=step,
                        timestamp=time.time(),
                        tool_call_id=tool_call_id,
                        tool_name=tool_name,
                        args=tc.arguments,
                    )
                )
                result = self.tool_runtime.run_tool_call(tc)
                emit(
                    ToolCallFinished(
                        run_index=run_index,
                        step=step,
                        timestamp=time.time(),
                        tool_call_id=tool_call_id,
                        tool_name=tool_name,
                        result=result,
                    )
                )
                self._record_llm_message(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call_id,
                        "content": result.model_text,
                    }
                )

            # 5) token 预算检查（步数上限由 while 条件处理）
            if self._budget_exhausted(state.total_tokens):
                final_text, conclude_built = self._conclude(schemas, step, run_index, emit)
                _consume_summary(conclude_built.summary, step + 1)
                status = RunStatus.BUDGET
                break
        else:
            # while 未 break，达到最大步数
            final_text, conclude_built = self._conclude(schemas, step, run_index, emit)
            _consume_summary(conclude_built.summary, step + 1)
            status = RunStatus.MAX_STEPS

        # ------------ 运行结束 -------------
        # 保存到历史：final_text 是本次运行的最后一条消息（id 最后）
        self._record_llm_message({"role": "assistant", "content": final_text})
        result = state.snapshot(
            final_text=final_text,
            status=status,
            steps=step,
            duration_seconds=(datetime.now() - session_started).total_seconds(),
        )

        emit(
            AgentFinished(
                run_index=run_index,
                step=result.steps,
                timestamp=time.time(),
                result=result,
            )
        )

        return result

    # -------------------- 终止兜底（修复残渣 bug） --------------------
    _CONCLUDE_INSTRUCTION = (
        "本轮为最终收尾——可用步数已用尽。请你基于以上全部信息，"
        "用简洁中文给出最终结论或下一步建议。务必只输出普通文本，"
        "不要输出任何工具调用语法（如 <tool_calls>），也不要试图继续调用工具。"
    )

    def _conclude(
        self,
        schemas,
        step,
        run_index,
        emit: Callable[[AgentEvent], None],
    ) -> "tuple[str, ContextBuildResult]":
        """在预算耗尽或达到最大步数时，收敛为纯文本最终结论。

        三层防线：
        1. 追加收尾指令（语义约束：告诉模型"为何收尾、收成什么样"）。
        2. 主通道 invoke(tools, tool_choice="none")：仍带工具，但结构性禁止
           本次产出 tool_calls，逼出纯文本。
        3. 降级 invoke（不带工具）：不支持 none 时用无工具调用（收尾指令仍在）。

        绝不返回消息列表或原始调用段，最终兜底为确定性提示。
        收尾调用是真实花费：成功时通过运行事件把用量与归因交给运行状态。
        返回 (文本, 本次构建结果)，调用方按原顺序消费构建结果里的摘要结果。
        """
        # 上下文仍由 builder 构建，收尾指令只是本次请求的临时尾巴（不入历史）
        built = self.context_builder.build(
            self.system_prompt,
            extra_messages=[{"role": "user", "content": self._CONCLUDE_INSTRUCTION}],
        )
        final_messages = built.messages

        def _emit_finished(resp, sent_schemas) -> None:
            usage = resp.usage or {}
            prompt_tokens = usage.get("prompt_tokens")
            attribution = attribute_input(
                built,
                sent_schemas,
                prompt_tokens if isinstance(prompt_tokens, int) and prompt_tokens > 0 else None,
            )
            emit(
                LLMFinished(
                    run_index=run_index,
                    step=step + 1,
                    timestamp=time.time(),
                    phase="conclude",
                    response=resp,
                    attribution=attribution,
                )
            )

        # 主通道：保留工具但强制 tool_choice="none"
        if schemas:
            try:
                resp = self.llm.invoke(messages=final_messages, tools=schemas, tool_choice="none")
                text = (resp.content or "").strip()
                if text:
                    _emit_finished(resp, schemas)
                    return text, built
            except Exception:
                pass

        # 降级：无工具/不支持 none 时用普通 invoke
        try:
            resp = self.llm.invoke(final_messages)
            text = (resp.content or "").strip()
            if text:
                _emit_finished(resp, None)
                return text, built
        except Exception:
            pass

        # 确定性兜底（主/降级通道都失败，没有真实调用，不产生 usage）
        fallback = f"[已达到最大步数 max_steps={self.max_steps}，请告诉我是否继续。]"
        return fallback, built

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
        self.context_builder.history.append(recorded)
        return recorded
