"""CodeAgent 为独立具体类、不再接受配置与历史参数（Seam A）。"""

import pytest
from helpers import make_agent, make_context_builder, make_history

from agents.agent.code_agent import CodeAgent
from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType
from agents.tools.registry import ToolRegistry
from agents.tools.runtime import ToolRuntime


class _OneRoundLLM:
    model = "fake-model"

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="done")
        yield LLMStreamChunk(type=LLMStreamChunkType.DONE, usage={"total_tokens": 1})

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")


def test_agent_base_module_is_gone():
    with pytest.raises(ImportError):
        import agents.core.agent  # noqa: F401


def test_code_agent_declares_no_base_class():
    assert CodeAgent.__bases__ == (object,)


def test_constructor_no_longer_accepts_config_or_history():
    llm = _OneRoundLLM()
    with pytest.raises(TypeError):
        CodeAgent(
            name="x",
            llm=llm,
            config=None,
            context_builder=make_context_builder(llm=llm),
            tool_runtime=ToolRuntime(ToolRegistry()),
        )
    with pytest.raises(TypeError):
        CodeAgent(
            name="x",
            llm=llm,
            history_manager=make_history(),
            context_builder=make_context_builder(llm=llm),
            tool_runtime=ToolRuntime(ToolRegistry()),
        )


def test_constructor_requires_context_builder():
    with pytest.raises(TypeError):
        CodeAgent(
            name="x",
            llm=_OneRoundLLM(),
            tool_runtime=ToolRuntime(ToolRegistry()),
        )


def test_forwarding_and_string_methods_are_gone():
    agent = make_agent(_OneRoundLLM())

    assert not hasattr(agent, "add_message")
    assert not hasattr(agent, "finalize_trace")
    assert "__str__" not in CodeAgent.__dict__
    assert "__repr__" not in CodeAgent.__dict__


def test_run_works_after_contract():
    agent = make_agent(_OneRoundLLM())

    result = agent.run("hi")

    assert result.final_text == "done"
