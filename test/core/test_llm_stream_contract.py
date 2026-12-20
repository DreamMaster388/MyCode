"""流式调用与非流式共用请求构造，入口只有 stream（Seam A）。"""

from types import SimpleNamespace

import pytest

from agents.core.llm import HelloAgentsLLM
from agents.core.llm_adapters import BaseLLMAdapter, OpenAIAdapter
from agents.core.llm_response import LLMResponse, LLMStreamChunkType

_SCHEMA = [
    {
        "type": "function",
        "function": {"name": "Read", "description": "读文件", "parameters": {}},
    }
]


class _RecordingCompletions:
    """同一份假 client 同时服务非流式与流式请求，并记录每次入参。"""

    def __init__(self):
        self.requests: list[dict] = []

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if kwargs.get("stream"):
            return [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(
                                content="答案", reasoning_content=None, tool_calls=None
                            ),
                            finish_reason="stop",
                        )
                    ],
                    model="served-model",
                )
            ]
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


def test_stream_only_interface_is_gone():
    assert "stream_invoke_with_tools" not in HelloAgentsLLM.__dict__
    assert "stream_invoke_with_tools" not in OpenAIAdapter.__dict__


def test_adapter_call_methods_are_both_abstract():
    assert BaseLLMAdapter.__abstractmethods__ == frozenset(
        {"create_client", "invoke", "stream"}
    )


@pytest.mark.parametrize("tools", [None, []])
def test_stream_without_tools_omits_tools_and_tool_choice(tools):
    adapter, recorder = _adapter_and_recorder()

    chunks = list(_client(adapter).stream([{"role": "user", "content": "hi"}], tools=tools))

    assert chunks[-1].type == LLMStreamChunkType.DONE
    assert isinstance(chunks[-1].result, LLMResponse)
    request = recorder.requests[0]
    assert request["stream"] is True
    assert "tools" not in request
    assert "tool_choice" not in request


def test_stream_with_tools_sends_tools_and_tool_choice():
    adapter, recorder = _adapter_and_recorder()

    list(
        _client(adapter).stream(
            [{"role": "user", "content": "hi"}], tools=_SCHEMA, tool_choice="none"
        )
    )

    request = recorder.requests[0]
    assert request["tools"] == _SCHEMA
    assert request["tool_choice"] == "none"
    assert request["stream"] is True


def test_stream_and_invoke_send_identical_request_fields():
    adapter, recorder = _adapter_and_recorder()
    client = _client(adapter)

    for tools, choice in ((None, "auto"), (_SCHEMA, "auto"), (_SCHEMA, "none")):
        client.invoke([{"role": "user", "content": "hi"}], tools=tools, tool_choice=choice)
        list(client.stream([{"role": "user", "content": "hi"}], tools=tools, tool_choice=choice))

    non_stream, streamed = recorder.requests[0], recorder.requests[1]
    assert {k: v for k, v in non_stream.items() if k != "stream"} == {
        k: v for k, v in streamed.items() if k != "stream"
    }
    non_stream, streamed = recorder.requests[2], recorder.requests[3]
    assert {k: v for k, v in non_stream.items() if k != "stream"} == {
        k: v for k, v in streamed.items() if k != "stream"
    }
    non_stream, streamed = recorder.requests[4], recorder.requests[5]
    assert {k: v for k, v in non_stream.items() if k != "stream"} == {
        k: v for k, v in streamed.items() if k != "stream"
    }


def test_stream_done_result_matches_non_stream_result_for_same_payload():
    adapter, _ = _adapter_and_recorder()
    client = _client(adapter)

    invoked = client.invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA)
    streamed = list(client.stream([{"role": "user", "content": "hi"}], tools=_SCHEMA))[-1].result

    assert streamed.content == invoked.content == "答案"
    assert streamed.model == invoked.model == "served-model"
    assert streamed.finish_reason == invoked.finish_reason == "stop"
    assert streamed.tool_calls == invoked.tool_calls == []
