"""非流式调用只有一个入口，工具由可选参数决定（Seam A）。"""

from types import SimpleNamespace

import pytest

from agents.core.llm import HelloAgentsLLM
from agents.core.llm_adapters import OpenAIAdapter
from agents.core.llm_response import LLMResponse

_SCHEMA = [
    {
        "type": "function",
        "function": {"name": "Read", "description": "读文件", "parameters": {}},
    }
]


class _RecordingCompletions:
    def __init__(self):
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        message = SimpleNamespace(content="答案", tool_calls=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            model="served-model",
        )


def _adapter_and_recorder():
    adapter = OpenAIAdapter(
        api_key="test-key", base_url="http://localhost:9/v1", timeout=1, model="configured-model"
    )
    recorder = _RecordingCompletions()
    adapter._client = SimpleNamespace(chat=SimpleNamespace(completions=recorder))
    return adapter, recorder


def _client(adapter):
    client = HelloAgentsLLM(
        model="configured-model",
        api_key="test-key",
        base_url="http://localhost:9/v1",
        time_out=1,
    )
    client._adapter = adapter
    return client


def test_tool_only_invoke_interface_is_gone():
    assert "invoke_with_tools" not in HelloAgentsLLM.__dict__
    assert "invoke_with_tools" not in OpenAIAdapter.__dict__


@pytest.mark.parametrize("tools", [None, []])
def test_no_tools_sends_neither_tools_nor_tool_choice(tools):
    adapter, recorder = _adapter_and_recorder()

    result = _client(adapter).invoke([{"role": "user", "content": "hi"}], tools=tools)

    assert isinstance(result, LLMResponse)
    request = recorder.requests[0]
    assert "tools" not in request
    assert "tool_choice" not in request


def test_non_empty_tools_sends_tools_and_tool_choice():
    adapter, recorder = _adapter_and_recorder()

    _client(adapter).invoke(
        [{"role": "user", "content": "hi"}], tools=_SCHEMA, tool_choice="none"
    )

    request = recorder.requests[0]
    assert request["tools"] == _SCHEMA
    assert request["tool_choice"] == "none"


def test_tool_choice_defaults_to_auto_when_tools_present():
    adapter, recorder = _adapter_and_recorder()

    _client(adapter).invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA)

    assert recorder.requests[0]["tool_choice"] == "auto"


def test_adapter_invoke_accepts_optional_tools_directly():
    adapter, recorder = _adapter_and_recorder()

    response = adapter.invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA)

    assert isinstance(response, LLMResponse)
    assert recorder.requests[0]["tools"] == _SCHEMA
    assert recorder.requests[0]["tool_choice"] == "auto"


def test_adapter_invoke_without_tools_omits_tool_fields():
    adapter, recorder = _adapter_and_recorder()

    adapter.invoke([{"role": "user", "content": "hi"}])

    assert "tools" not in recorder.requests[0]
    assert "tool_choice" not in recorder.requests[0]
