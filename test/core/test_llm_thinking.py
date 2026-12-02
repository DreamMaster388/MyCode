"""思考能力探测：推理内容不再依赖模型名白名单（Seam C）。"""
from types import SimpleNamespace

import pytest

from agents.core.llm_adapters import OpenAIAdapter
from agents.core.llm_response import LLMStreamChunkType


def _adapter(payload, model="deepseek-v4-flash"):
    adapter = OpenAIAdapter(
        api_key="test-key",
        base_url="http://localhost:9/v1",
        timeout=1,
        model=model,
    )
    adapter._client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_: payload)
        )
    )
    return adapter


def _chunk(reasoning=None, content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    if reasoning is not None:
        delta.reasoning_content = reasoning
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=None)]
    )


def _completion(content="答案", reasoning=None):
    message = SimpleNamespace(content=content, tool_calls=None)
    if reasoning is not None:
        message.reasoning_content = reasoning
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        model="fake-model",
    )


def test_stream_with_tools_collects_reasoning_for_plain_model_name():
    adapter = _adapter([_chunk(reasoning="先"), _chunk(reasoning="想", content="答案")])

    chunks = list(
        adapter.stream_invoke_with_tools([{"role": "user", "content": "hi"}], [])
    )

    thinking = [c for c in chunks if c.type == LLMStreamChunkType.THINKING]
    assert [c.text for c in thinking] == ["先", "想"]
    done = chunks[-1]
    assert done.type == LLMStreamChunkType.DONE
    assert done.reasoning_content == "先想"
    assert done.text == "答案"


def test_stream_without_reasoning_yields_no_thinking():
    adapter = _adapter([_chunk(content="答案")])

    chunks = list(
        adapter.stream_invoke_with_tools([{"role": "user", "content": "hi"}], [])
    )

    assert not [c for c in chunks if c.type == LLMStreamChunkType.THINKING]
    assert chunks[-1].reasoning_content is None


def test_non_stream_invoke_returns_reasoning_for_plain_model_name():
    adapter = _adapter(_completion(content="答案", reasoning="推理"))

    response = adapter.invoke([{"role": "user", "content": "hi"}])

    assert response.content == "答案"
    assert response.reasoning_content == "推理"


def test_non_stream_invoke_falls_back_to_choice_level_reasoning():
    choice = SimpleNamespace(
        message=SimpleNamespace(content="答案", tool_calls=None),
        reasoning_content="备选推理",
    )
    adapter = _adapter(SimpleNamespace(choices=[choice], model="fake-model"))

    response = adapter.invoke([{"role": "user", "content": "hi"}])

    assert response.reasoning_content == "备选推理"


def test_legacy_stream_invoke_collects_reasoning():
    adapter = _adapter([_chunk(reasoning="推", content=None), _chunk(content="答")])

    assert list(adapter.stream_invoke([{"role": "user", "content": "hi"}])) == ["答"]

    assert adapter.last_status.reasoning_content == "推"
