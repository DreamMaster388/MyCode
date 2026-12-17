"""构造期装配：三个上下文开关分别决定组件是否参与请求。"""
from agents.agent.code_agent import CodeAgent
from agents.core.app_config import Config
from agents.core.llm_response import (
    LLMResponse,
    LLMStreamChunk,
    LLMStreamChunkType,
    ToolCall,
)
from agents.core.message import Message
from agents.tools.base import Tool
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolResponse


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

    def __init__(self, tool_calls=None):
        self.requests = []
        self.tool_calls = tool_calls
        self._round = 0

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.requests.append(list(messages))
        if self._round == 0 and self.tool_calls:
            self._round += 1
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                tool_calls=self.tool_calls,
                usage={"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            )
        else:
            self._round += 1
            yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="done")
            yield LLMStreamChunk(
                type=LLMStreamChunkType.DONE,
                usage={"prompt_tokens": 20, "completion_tokens": 2, "total_tokens": 22},
            )

    def invoke(self, *args, **kwargs):
        raise AssertionError("summary not expected")

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")


class _SummaryLLM(_RecordingLLM):
    def __init__(self):
        super().__init__(tool_calls=None)
        self.summary_calls = 0

    def invoke(self, messages, **kwargs):
        self.summary_calls += 1
        return LLMResponse(
            content="SUMMARY",
            model=self.model,
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
        )


def _config(**context) -> Config:
    return Config(
        trace={"enabled": False},
        context=context,
    )


def _agent(llm, config: Config, tool: Tool | None = None) -> CodeAgent:
    registry = ToolRegistry()
    if tool is not None:
        registry.register_tool(tool)
    return CodeAgent(
        name="assembly-check",
        llm=llm,
        tool_registry=registry,
        system_prompt="SYS",
        config=config,
        max_steps=3,
    )


def _second_tool_message(llm: _RecordingLLM) -> str:
    second = llm.requests[1]
    tool_messages = [message for message in second if message.get("role") == "tool"]
    assert len(tool_messages) == 1
    return tool_messages[0]["content"]


def test_all_switches_off_keeps_full_tool_output_and_hides_recall():
    long_text = "x" * 200
    tool = _LongOutputTool(long_text)
    llm = _RecordingLLM(tool_calls=[ToolCall(id="c1", name="LongOutput", arguments="{}")])
    agent = _agent(llm, _config(), tool)

    list(agent.stream_run("run"))

    assert tool.calls == 1
    assert _second_tool_message(llm) == long_text
    assert agent.tool_registry.get_tool("Recall") is None


def test_only_truncation_prunes_tool_output_and_hides_recall():
    long_text = "x" * 200
    tool = _LongOutputTool(long_text)
    llm = _RecordingLLM(tool_calls=[ToolCall(id="c1", name="LongOutput", arguments="{}")])
    agent = _agent(
        llm,
        _config(
            truncation={
                "enabled": True,
                "threshold": 50,
                "head_chars": 20,
                "tail_chars": 10,
            }
        ),
        tool,
    )

    list(agent.stream_run("run"))

    content = _second_tool_message(llm)
    assert "已裁剪" in content
    assert len(content) < len(long_text)
    assert agent.tool_registry.get_tool("Recall") is None


def test_only_recall_registers_tool_without_truncation():
    long_text = "x" * 200
    tool = _LongOutputTool(long_text)
    llm = _RecordingLLM(tool_calls=[ToolCall(id="c1", name="LongOutput", arguments="{}")])
    agent = _agent(llm, _config(recall={"enabled": True}), tool)

    list(agent.stream_run("run"))

    assert _second_tool_message(llm) == long_text
    assert agent.tool_registry.get_tool("Recall") is not None


def test_summary_off_sends_existing_summary_as_user():
    llm = _RecordingLLM()
    agent = _agent(llm, _config())
    agent.history_manager.append(Message("OLD SUMMARY", "summary", replace=[0]))

    list(agent.stream_run("run"))

    sent = llm.requests[0]
    assert {"role": "user", "content": "OLD SUMMARY"} in sent
    assert all(message.get("role") != "summary" for message in sent)


def test_only_summary_generates_summary_and_hides_recall():
    llm = _SummaryLLM()
    agent = _agent(
        llm,
        _config(
            window=100,
            compression_threshold=0.5,
            summary={"enabled": True, "keep_rounds": 1},
        ),
    )
    for content, role in (
        ("u0 " + "x" * 300, "user"),
        ("a1 " + "x" * 300, "assistant"),
        ("u2 " + "x" * 300, "user"),
        ("a3 " + "x" * 300, "assistant"),
    ):
        agent.history_manager.append(Message(content, role))

    list(agent.stream_run("run"))

    assert llm.summary_calls == 1
    assert any(
        message.role == "summary"
        for message in agent.history_manager.get_history()
    )
    assert agent.tool_registry.get_tool("Recall") is None
