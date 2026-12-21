"""Ticket 02 验收：工具区。

假 LLM 发出 tool_call，真实 CodeAgent 执行假工具并回填 tool 消息；
断言按工具名聚合的输入 token 与调用次数。不联网、不执行真实工具。
"""

from __future__ import annotations

from helpers import StreamLLM, make_agent, stream_chunks

from agents.agent.code_agent import CodeAgent
from agents.core.llm_response import ToolCall
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


def _usage(prompt_tokens: int) -> dict:
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": 1,
        "total_tokens": prompt_tokens + 1,
        "input_tokens": prompt_tokens,
        "output_tokens": 1,
        "cache_hit_tokens": 0,
        "cache_hit_available": True,
    }


def _done(usage: dict, tool_calls=None) -> list:
    return stream_chunks(usage=usage, tool_calls=tool_calls)


class _NoopTool(Tool):
    def __init__(self):
        super().__init__("Noop", "noop")

    def run(self, parameters):
        return ToolResponse.success("ok")

    def get_parameters(self):
        return []


def _agent(llm) -> CodeAgent:
    registry = ToolRegistry()
    registry.register_tool(_NoopTool())
    return make_agent(
        llm,
        name="tool-usage",
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        max_steps=5,
    )


def test_tool_area_aggregates_args_and_result_by_name():
    llm = StreamLLM(
        [
            _done(_usage(100), tool_calls=[ToolCall(id="c1", name="Noop", arguments="{}")]),
            _done(_usage(50)),
        ]
    )
    agent = _agent(llm)

    usage = agent.run("fix it").context_usage

    assert usage.tools["Noop"].calls == 1
    assert usage.tools["Noop"].input_tokens > 0
    assert usage.tools["Noop"].input_tokens <= (
        usage.categories["assistant"] + usage.categories["tool_result"]
    )
    assert usage.categories["tool_schema"] > 0
    assert "tool_schema" not in usage.tools


def test_unknown_tool_and_argument_error_still_count():
    llm = StreamLLM(
        [
            _done(
                _usage(100),
                tool_calls=[
                    ToolCall(id="c1", name="Noop", arguments="{bad"),
                    ToolCall(id="c2", name="Ghost", arguments="{}"),
                ],
            ),
            _done(_usage(50)),
        ]
    )
    agent = _agent(llm)

    usage = agent.run("fix it").context_usage

    assert usage.tools["Noop"].calls == 1
    assert usage.tools["Ghost"].calls == 1
    assert usage.tools["Noop"].input_tokens > 0
    assert usage.tools["Ghost"].input_tokens > 0


def test_tool_tokens_accumulate_when_context_is_resent():
    def _tokens(rounds):
        agent = _agent(StreamLLM(rounds))
        return agent.run("fix it").context_usage.tools["Noop"].input_tokens

    one_call = _tokens(
        [
            _done(_usage(100), tool_calls=[ToolCall(id="c1", name="Noop", arguments="{}")]),
            _done(_usage(50)),
        ]
    )
    two_calls = _tokens(
        [
            _done(_usage(100), tool_calls=[ToolCall(id="c1", name="Noop", arguments="{}")]),
            _done(_usage(100), tool_calls=[ToolCall(id="c2", name="Noop", arguments="{}")]),
            _done(_usage(50)),
        ]
    )

    assert two_calls > one_call
