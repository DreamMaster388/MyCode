"""15 AskUser 工具契约（Seam A）。"""
import pytest

from agents.tools.errors import ToolErrorCode
from agents.tools.response import ToolStatus
from agents.web.ask_user_tool import CANCEL_TEXT, AskUserTool


class RecordingRequester:
    """记录请求并返回预设答案。"""

    def __init__(self, answer="B"):
        self.answer = answer
        self.calls = []

    def __call__(self, question, options, allow_input, source):
        self.calls.append((question, list(options), allow_input, source))
        return self.answer


def _params(**overrides):
    payload = {
        "question": "选哪个？",
        "options": ["A", "B"],
        "allow_input": False,
    }
    payload.update(overrides)
    return payload


def test_tool_returns_selected_option():
    requester = RecordingRequester("B")
    tool = AskUserTool(requester)

    response = tool.run(_params())

    assert response.status is ToolStatus.SUCCESS
    assert response.text == "B"
    assert response.data["value"] == "B"
    assert requester.calls == [("选哪个？", ["A", "B"], False, "model")]


def test_tool_forwards_internal_approval_source():
    requester = RecordingRequester("仅本次")
    tool = AskUserTool(requester)

    response = tool.run(_params(), source="approval")

    assert response.status is ToolStatus.SUCCESS
    assert requester.calls == [("选哪个？", ["A", "B"], False, "approval")]


def test_tool_dedupes_options_by_first_occurrence():
    requester = RecordingRequester()
    tool = AskUserTool(requester)

    tool.run(_params(options=["A", "B", "A"]))

    assert requester.calls[0][1] == ["A", "B"]


def test_tool_cancel_returns_fixed_string_as_success():
    requester = RecordingRequester(CANCEL_TEXT)
    tool = AskUserTool(requester)

    response = tool.run(_params())

    assert response.status is ToolStatus.SUCCESS
    assert response.text == "用户取消了选择"


@pytest.mark.parametrize(
    "payload, field",
    [
        ({"question": "", "options": ["A"], "allow_input": False}, "question"),
        ({"question": "   ", "options": ["A"], "allow_input": False}, "question"),
        ({"options": ["A"], "allow_input": False}, "question"),
        ({"question": "q", "options": [], "allow_input": False}, "options"),
        ({"question": "q", "options": ["A", ""], "allow_input": False}, "options"),
        ({"question": "q", "options": ["A", 1], "allow_input": False}, "options"),
        ({"question": "q", "allow_input": False}, "options"),
        ({"question": "q", "options": ["A"], "allow_input": "yes"}, "allow_input"),
    ],
)
def test_tool_rejects_invalid_parameters(payload, field):
    tool = AskUserTool(RecordingRequester())

    response = tool.run(payload)

    assert response.status is ToolStatus.ERROR
    assert response.error_info["code"] == ToolErrorCode.INVALID_PARAM
    assert field in response.text


def test_tool_schema_exposes_string_array_options():
    tool = AskUserTool(RecordingRequester())

    parameters = {param.name: param for param in tool.get_parameters()}
    assert parameters["question"].required is True
    assert parameters["options"].required is True
    assert parameters["options"].type == "array"
    assert parameters["allow_input"].required is True
    assert parameters["allow_input"].type == "boolean"

    schema = tool.to_openai_schema()
    options = schema["function"]["parameters"]["properties"]["options"]
    assert options["type"] == "array"
    assert options["items"] == {"type": "string"}


class _CapturingLLM:
    """捕获 agent 实际发给模型的 tools schema。"""

    model = "fake-model"

    def __init__(self):
        self.tools = None

    def stream_invoke_with_tools(self, messages, tools, tool_choice="auto", **kwargs):
        self.tools = tools
        from agents.core.llm_response import LLMStreamChunk, LLMStreamChunkType

        yield LLMStreamChunk(type=LLMStreamChunkType.CONTENT, text="完成")
        yield LLMStreamChunk(type=LLMStreamChunkType.DONE)

    def invoke_with_tools(self, *args, **kwargs):
        raise AssertionError("not used")

    def invoke(self, *args, **kwargs):
        raise AssertionError("not used")


def test_agent_sends_options_as_string_array_schema():
    from agents.agent.code_agent import CodeAgent
    from agents.core.config import Config
    from agents.tools.registry import ToolRegistry

    llm = _CapturingLLM()
    registry = ToolRegistry()
    registry.register_tool(AskUserTool(RecordingRequester()))
    agent = CodeAgent(
        name="schema-check",
        llm=llm,
        config=Config(
            trace_enabled=False,
            skills_enabled=False,
            subagent_enabled=False,
            todowrite_enabled=False,
            devlog_enabled=False,
            context_summary_enabled=False,
            context_truncation_enabled=False,
            context_recall_enabled=False,
        ),
        tool_registry=registry,
        max_steps=2,
    )

    assert list(agent.stream_run("hi"))

    schema = next(
        tool for tool in llm.tools
        if tool["function"]["name"] == "AskUser"
    )
    options = schema["function"]["parameters"]["properties"]["options"]
    assert options["type"] == "array"
    assert options["items"] == {"type": "string"}


def test_web_factory_registers_ask_user(tmp_path, monkeypatch):
    import agents.web.agent_factory as factory
    from agents.core.config import Config as RealConfig
    from agents.web.session import BindConfig, WebSession

    class FakeLLM:
        model = "fake-model"

        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(factory, "HelloAgentsLLM", FakeLLM)
    monkeypatch.setattr(
        factory,
        "Config",
        lambda **kwargs: RealConfig(trace_dir=str(tmp_path / "traces"), **kwargs),
    )

    root = tmp_path / "startup"
    (root / "proj").mkdir(parents=True)
    session = WebSession(root, BindConfig())
    try:
        session.add_workspace("proj")
        tool = session.agent.tool_registry.get_tool("AskUser")
        assert tool is not None
        assert tool.name == "AskUser"
    finally:
        session.shutdown()


def test_eval_and_builtin_do_not_register_ask_user(tmp_path, monkeypatch):
    import agents.tools.builtin as builtin
    import eval.agent_runner as eval_runner

    class FakeLLM:
        model = "fake-model"

        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(eval_runner, "HelloAgentsLLM", FakeLLM)
    workdir = tmp_path / "eval-work"
    workdir.mkdir()

    agent = eval_runner.build_agent(str(workdir), max_steps=1)

    assert agent.tool_registry.get_tool("AskUser") is None
    assert "AskUserTool" not in getattr(builtin, "__all__", [])
    assert not hasattr(builtin, "AskUserTool")


def test_object_array_tools_are_not_declared_as_string_arrays(tmp_path):
    from agents.agent.code_agent import CodeAgent
    from agents.core.config import Config
    from agents.tools.builtin import MultiEditTool, TodoWriteTool
    from agents.tools.registry import ToolRegistry

    todo = TodoWriteTool(
        project_root=str(tmp_path),
        persistence_dir=str(tmp_path / "todos"),
    )
    multi = MultiEditTool(project_root=str(tmp_path))
    for tool, field in ((todo, "todos"), (multi, "edits")):
        prop = tool.to_openai_schema()["function"]["parameters"]["properties"][field]
        assert prop["type"] == "array"
        assert prop.get("items") != {"type": "string"}

    llm = _CapturingLLM()
    registry = ToolRegistry()
    registry.register_tool(todo)
    registry.register_tool(multi)
    agent = CodeAgent(
        name="object-array-check",
        llm=llm,
        config=Config(
            trace_enabled=False,
            skills_enabled=False,
            subagent_enabled=False,
            todowrite_enabled=False,
            devlog_enabled=False,
            context_summary_enabled=False,
            context_truncation_enabled=False,
            context_recall_enabled=False,
        ),
        tool_registry=registry,
        max_steps=2,
    )

    assert list(agent.stream_run("hi"))

    by_name = {tool["function"]["name"]: tool for tool in llm.tools}
    for name, field in (("TodoWrite", "todos"), ("MultiEdit", "edits")):
        prop = by_name[name]["function"]["parameters"]["properties"][field]
        assert prop.get("items") != {"type": "string"}


def test_tool_ignores_model_supplied_source():
    requester = RecordingRequester()
    tool = AskUserTool(requester)
    payload = _params()
    payload["source"] = "approval"

    tool.run(payload)

    assert requester.calls[0][3] == "model"
