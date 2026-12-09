"""15 AskUser 工具契约（Seam A）。"""
import json

import pytest

from agents.tools.errors import ToolErrorCode
from agents.tools.registry import ToolRegistry
from agents.tools.response import ToolStatus
from agents.web.ask_user_tool import (
    USER_CANCELLED,
    AskUserAnswer,
    AskUserCancelled,
    AskUserTool,
)


class RecordingRequester:
    """记录整批请求并返回预设答案。"""

    def __init__(self, answers=(), cancelled=False):
        self.answers = list(answers)
        self.cancelled = cancelled
        self.calls = []

    def __call__(self, questions, source):
        self.calls.append((tuple(questions), source))
        if self.cancelled:
            raise AskUserCancelled()
        return list(self.answers)


def _questions():
    return [
        {"question": "选哪个？", "options": ["A", "B"], "allow_input": False},
        {"question": "补充说明？", "options": ["X"], "allow_input": True},
    ]


def test_tool_returns_one_answer_per_question():
    requester = RecordingRequester([
        AskUserAnswer("选哪个？", "B"),
        AskUserAnswer("补充说明？", "hello"),
    ])
    tool = AskUserTool(requester)

    response = tool.run({"questions": _questions()})

    assert response.status is ToolStatus.SUCCESS
    payload = json.loads(response.text)
    assert payload == {"answers": [
        {"question": "选哪个？", "answer": "B"},
        {"question": "补充说明？", "answer": "hello"},
    ]}
    assert response.data["answers"] == payload["answers"]
    asked, source = requester.calls[0]
    assert source == "model"
    assert [
        (item.question, item.options, item.allow_input) for item in asked
    ] == [
        ("选哪个？", ("A", "B"), False),
        ("补充说明？", ("X",), True),
    ]


def test_tool_forwards_internal_approval_source():
    requester = RecordingRequester([AskUserAnswer("选哪个？", "A")])
    tool = AskUserTool(requester)

    response = tool.run(
        {"questions": [_questions()[0]]}, source="approval"
    )

    assert response.status is ToolStatus.SUCCESS
    assert requester.calls[0][1] == "approval"


def test_tool_dedupes_options_per_question():
    requester = RecordingRequester([AskUserAnswer("选哪个？", "A")])
    tool = AskUserTool(requester)

    tool.run({"questions": [
        {"question": "选哪个？", "options": ["A", "B", "A"], "allow_input": False},
    ]})

    assert requester.calls[0][0][0].options == ("A", "B")


def test_text_only_question_is_allowed_with_free_input():
    requester = RecordingRequester([AskUserAnswer("分支名？", "fix/x")])
    tool = AskUserTool(requester)

    response = tool.run({"questions": [
        {"question": "分支名？", "allow_input": True},
    ]})

    assert response.status is ToolStatus.SUCCESS
    assert requester.calls[0][0][0].options == ()
    assert json.loads(response.text)["answers"] == [
        {"question": "分支名？", "answer": "fix/x"},
    ]


def test_text_only_question_accepts_empty_options():
    requester = RecordingRequester([AskUserAnswer("分支名？", "fix/x")])
    tool = AskUserTool(requester)

    response = tool.run({"questions": [
        {"question": "分支名？", "options": [], "allow_input": True},
    ]})

    assert response.status is ToolStatus.SUCCESS


def test_tool_cancel_returns_error():
    requester = RecordingRequester(cancelled=True)
    tool = AskUserTool(requester)

    response = tool.run({"questions": [_questions()[0]]})

    assert response.status is ToolStatus.ERROR
    assert response.error_info["code"] == "USER_CANCELLED"
    assert response.text == (
        "the user cancelled this AskUser call and does not want this question "
        "asked again in this run. Continue with a sensible default or explain "
        "what you need."
    )


@pytest.mark.parametrize(
    "payload, field",
    [
        ({}, "questions"),
        ({"questions": []}, "questions"),
        ({"questions": "x"}, "questions"),
        ({"questions": ["x"]}, "questions[0]"),
        ({"questions": [{"question": "", "options": ["A"],
                         "allow_input": False}]}, "questions[0].question"),
        ({"questions": [{"options": ["A"], "allow_input": False}]},
         "questions[0].question"),
        ({"questions": [{"question": "q", "options": [],
                         "allow_input": False}]}, "questions[0].options"),
        ({"questions": [{"question": "q", "options": ["A", ""],
                         "allow_input": False}]}, "questions[0].options"),
        ({"questions": [{"question": "q", "options": ["A", 1],
                         "allow_input": False}]}, "questions[0].options"),
        ({"questions": [{"question": "q", "allow_input": False}]},
         "questions[0].options"),
        ({"questions": [{"question": "q", "options": ["A"]}]},
         "questions[0].allow_input"),
        ({"questions": [{"question": "q", "options": ["A"],
                         "allow_input": "yes"}]}, "questions[0].allow_input"),
    ],
)
def test_tool_rejects_invalid_parameters(payload, field):
    tool = AskUserTool(RecordingRequester())

    response = tool.run(payload)

    assert response.status is ToolStatus.ERROR
    assert response.error_info["code"] == ToolErrorCode.INVALID_PARAM
    assert field in response.text


def test_tool_schema_exposes_questions_object_array():
    tool = AskUserTool(RecordingRequester())

    parameters = {param.name: param for param in tool.get_parameters()}
    assert set(parameters) == {"questions"}
    assert parameters["questions"].required is True
    assert parameters["questions"].type == "array"

    items = parameters["questions"].items
    assert items["type"] == "object"
    assert set(items["properties"]) == {"question", "options", "allow_input"}
    assert items["required"] == ["question", "allow_input"]
    assert items["properties"]["options"]["type"] == "array"
    assert items["properties"]["options"]["items"] == {"type": "string"}

    schema = tool.to_openai_schema()
    questions = schema["function"]["parameters"]["properties"]["questions"]
    assert questions["type"] == "array"
    assert questions["items"]["type"] == "object"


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


def test_agent_sends_questions_object_array_schema():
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
    questions = schema["function"]["parameters"]["properties"]["questions"]
    assert questions["type"] == "array"
    assert questions["items"]["type"] == "object"
    assert questions["items"]["properties"]["options"]["items"] == {
        "type": "string"
    }


def test_cancelled_choice_does_not_trip_circuit_breaker():
    registry = ToolRegistry()
    registry.register_tool(AskUserTool(RecordingRequester(cancelled=True)))

    for _ in range(3):
        response = registry.execute_tool(
            "AskUser", {"questions": [_questions()[0]]}
        )
        assert response.status is ToolStatus.ERROR
        assert response.error_info["code"] == USER_CANCELLED

    assert registry.circuit_breaker.is_open("AskUser") is False
    assert registry.circuit_breaker.failure_counts["AskUser"] == 0


def test_tool_ignores_model_supplied_source():
    requester = RecordingRequester([AskUserAnswer("选哪个？", "A")])
    tool = AskUserTool(requester)
    payload = {"questions": [_questions()[0]], "source": "approval"}

    tool.run(payload)

    assert requester.calls[0][1] == "model"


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
