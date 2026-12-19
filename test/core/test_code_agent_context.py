"""CodeAgent 上下文行为：工具结果全文进入下一次请求。"""

from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config
from agents.core.llm_response import LLMResponse, LLMStreamChunk, LLMStreamChunkType, ToolCall
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse
from agents.tools.runtime import ToolRuntime


class _LongOutputTool(Tool):
    def __init__(self, output: str):
        super().__init__("LongOutput", "返回超长文本")
        self.output = output
        self.calls = 0

    def run(self, parameters):
        self.calls += 1
        return ToolResponse.success(self.output)

    def get_parameters(self):
        return []


class _RecordingLLM:
    model = "fake-model"

    def __init__(self, first_prompt_tokens=10, second_prompt_tokens=20):
        self.requests = []
        self._round = 0
        self.first_prompt_tokens = first_prompt_tokens
        self.second_prompt_tokens = second_prompt_tokens

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.requests.append(list(messages))
        if self._round == 0:
            self._round += 1
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=[ToolCall(id="call-1", name="LongOutput", arguments="{}")],
                usage={
                    "prompt_tokens": self.first_prompt_tokens,
                    "completion_tokens": 1,
                    "total_tokens": self.first_prompt_tokens + 1,
                },
            )
        else:
            self._round += 1
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="done")
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                usage={
                    "prompt_tokens": self.second_prompt_tokens,
                    "completion_tokens": 2,
                    "total_tokens": self.second_prompt_tokens + 2,
                },
            )

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")


class _ConcludeLLM(_RecordingLLM):
    def __init__(self):
        super().__init__()
        self.conclude_requests = []

    def invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.conclude_requests.append(list(messages))
        return LLMResponse(
            content="concluded",
            model=self.model,
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        )


def _config() -> Config:
    return Config(
        trace={"enabled": False},
    )


def test_tool_output_full_text_reaches_next_request(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    long_text = "\n".join(f"line {i}" for i in range(3000))
    registry = ToolRegistry()
    tool = _LongOutputTool(long_text)
    registry.register_tool(tool)
    llm = _RecordingLLM()
    agent = CodeAgent(
        name="context-check",
        llm=llm,
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        config=_config(),
        max_steps=3,
    )

    list(agent.stream_run("run"))

    assert tool.calls == 1
    assert len(llm.requests) == 2
    second = llm.requests[1]
    tool_messages = [m for m in second if m.get("role") == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0]["content"] == long_text
    assert tool_messages[0]["tool_call_id"] == "call-1"
    assert "完整内容见" not in tool_messages[0]["content"]
    assert list(tmp_path.iterdir()) == []


def test_agent_records_prompt_tokens_on_builder(monkeypatch):
    registry = ToolRegistry()
    registry.register_tool(_LongOutputTool("ok"))
    config = Config(
        trace={"enabled": False},
        context={
            "window": 200,
            "compression_threshold": 0.5,
            "summary": {"enabled": True},
        },
    )
    llm = _RecordingLLM(second_prompt_tokens=95)
    agent = CodeAgent(
        name="context-check",
        llm=llm,
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        config=config,
        max_steps=3,
    )
    recorded = []
    original = agent.context_builder.record_prompt_tokens

    def spy(result, prompt_tokens):
        recorded.append((result, prompt_tokens))
        original(result, prompt_tokens)

    monkeypatch.setattr(agent.context_builder, "record_prompt_tokens", spy)

    list(agent.stream_run("run"))

    assert [tokens for _, tokens in recorded] == [10, 95]
    assert [result.history_max_id for result, _ in recorded] == [0, 2]
    result = agent.context_builder.build("SYS")
    assert result.summary is not None


def test_conclude_instruction_is_temporary_and_not_recorded():
    registry = ToolRegistry()
    registry.register_tool(_LongOutputTool("ok"))
    llm = _ConcludeLLM()
    agent = CodeAgent(
        name="context-check",
        llm=llm,
        tool_runtime=ToolRuntime(registry),
        system_prompt="SYS",
        config=_config(),
        max_steps=1,
    )

    list(agent.stream_run("run"))

    assert len(llm.conclude_requests) == 1
    assert llm.conclude_requests[0][-1] == {
        "role": "user",
        "content": CodeAgent._CONCLUDE_INSTRUCTION,
    }
    assert all(
        message.content != CodeAgent._CONCLUDE_INSTRUCTION
        for message in agent.history_manager.get_history()
    )
