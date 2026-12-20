"""统一模型调用结果：一份定义、一套解析口径（Seam A）。"""

import dataclasses
from types import SimpleNamespace

from agents.core.llm_adapters import OpenAIAdapter
from agents.core.llm_response import LLMResponse, LLMStreamChunk, LLMStreamChunkType

_SCHEMA = [
    {"type": "function", "function": {"name": "Read", "description": "读", "parameters": {}}}
]


def _adapter(payload, model="configured-model"):
    adapter = OpenAIAdapter(
        api_key="test-key",
        base_url="http://localhost:9/v1",
        timeout=1,
        model=model,
    )
    adapter._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: payload))
    )
    return adapter


def _tool_call(tc_id="call-1", name="Read", arguments='{"path": "a.py"}'):
    return SimpleNamespace(id=tc_id, function=SimpleNamespace(name=name, arguments=arguments))


def _stream_tool_call(index=0, tc_id="call-1", name="Read", arguments='{"path": "a.py"}'):
    return SimpleNamespace(
        index=index, id=tc_id, function=SimpleNamespace(name=name, arguments=arguments)
    )


def _completion(
    content="答案",
    reasoning=None,
    choice_reasoning=None,
    tool_calls=None,
    model="served-model",
    usage=None,
    finish_reason="stop",
):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    if reasoning is not None:
        message.reasoning_content = reasoning
    choice = SimpleNamespace(message=message, finish_reason=finish_reason)
    if choice_reasoning is not None:
        choice.reasoning_content = choice_reasoning
    response = SimpleNamespace(choices=[choice], model=model)
    if usage is not None:
        response.usage = usage
    return response


def _chunk(
    content=None, reasoning=None, tool_calls=None, model=None, usage=None, finish_reason=None
):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    if reasoning is not None:
        delta.reasoning_content = reasoning
    chunk = SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)])
    if model is not None:
        chunk.model = model
    if usage is not None:
        chunk.usage = usage
    return chunk


# ---------------------------------------------------------------- 一份定义 --


def test_result_definition_is_the_agreed_field_list():
    assert [f.name for f in dataclasses.fields(LLMResponse)] == [
        "content",
        "model",
        "tool_calls",
        "usage",
        "latency_ms",
        "reasoning_content",
        "finish_reason",
    ]


def test_result_defaults_for_optional_fields():
    result = LLMResponse(content="正文", model="m")

    assert result.tool_calls == []
    assert result.usage == {}
    assert result.latency_ms == 0
    assert result.reasoning_content is None
    assert result.finish_reason is None


def test_tool_only_response_type_and_serialization_helpers_are_gone():
    import agents.core.llm_response as module

    assert not hasattr(module, "LLMToolResponse")
    assert "to_dict" not in LLMResponse.__dict__
    assert "__str__" not in LLMResponse.__dict__
    assert "to_dict" not in LLMStreamChunk.__dict__


# ---------------------------------------------------------------- 统一类型 --


def test_all_three_call_paths_return_the_same_result_type():
    plain = _adapter(_completion()).invoke([{"role": "user", "content": "hi"}])
    with_tools = _adapter(_completion()).invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA)
    streamed = list(_adapter([_chunk(content="答案")]).stream([{"role": "user", "content": "hi"}]))[
        -1
    ]

    assert type(plain) is LLMResponse
    assert type(with_tools) is LLMResponse
    assert streamed.type == LLMStreamChunkType.DONE
    assert type(streamed.result) is LLMResponse


# ------------------------------------------------------------ 字段口径统一 --


def test_missing_content_normalizes_to_empty_string_on_both_paths():
    plain = _adapter(_completion(content=None)).invoke([{"role": "user", "content": "hi"}])
    with_tools = _adapter(_completion(content=None)).invoke(
        [{"role": "user", "content": "hi"}], tools=_SCHEMA
    )

    assert plain.content == ""
    assert with_tools.content == ""


def test_model_prefers_served_model_and_falls_back_to_configured_on_both_paths():
    served = _adapter(_completion(model="served-model"))
    fallback = _adapter(_completion(model=None))

    assert served.invoke([{"role": "user", "content": "hi"}]).model == "served-model"
    assert served.invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA).model == "served-model"
    assert fallback.invoke([{"role": "user", "content": "hi"}]).model == "configured-model"
    assert (
        fallback.invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA).model
        == "configured-model"
    )


def test_reasoning_and_finish_reason_follow_one_rule_on_both_paths():
    message_level = _adapter(_completion(reasoning="推理", finish_reason="length"))
    choice_level = _adapter(_completion(choice_reasoning="备选推理"))
    no_reasoning = _adapter(_completion())

    for call in (
        lambda a: a.invoke([{"role": "user", "content": "hi"}]),
        lambda a: a.invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA),
    ):
        result = call(message_level)
        assert result.reasoning_content == "推理"
        assert result.finish_reason == "length"
        assert call(choice_level).reasoning_content == "备选推理"
        assert call(no_reasoning).reasoning_content is None


def test_tool_calls_are_parsed_by_the_single_parser_on_both_paths():
    payload = _completion(tool_calls=[_tool_call()])

    plain = _adapter(payload).invoke([{"role": "user", "content": "hi"}])
    with_tools = _adapter(payload).invoke([{"role": "user", "content": "hi"}], tools=_SCHEMA)

    assert [(tc.id, tc.name, tc.arguments) for tc in plain.tool_calls] == [
        ("call-1", "Read", '{"path": "a.py"}')
    ]
    assert plain.tool_calls == with_tools.tool_calls


def test_no_tool_calls_and_no_usage_are_empty_containers():
    result = _adapter(_completion()).invoke([{"role": "user", "content": "hi"}])

    assert result.tool_calls == []
    assert result.usage == {}


def test_stream_done_result_matches_non_stream_shape_for_the_same_payload():
    streamed = list(
        _adapter(
            [
                _chunk(reasoning="先想", model="served-model", finish_reason="stop"),
                _chunk(
                    content="答案",
                    tool_calls=[_stream_tool_call()],
                    usage={"prompt_tokens": 3},
                ),
            ]
        ).stream([{"role": "user", "content": "hi"}])
    )[-1].result

    assert streamed.content == "答案"
    assert streamed.reasoning_content == "先想"
    assert streamed.model == "served-model"
    assert streamed.finish_reason == "stop"
    assert [(tc.id, tc.name) for tc in streamed.tool_calls] == [("call-1", "Read")]
    assert streamed.usage["prompt_tokens"] == 3


def test_stream_done_model_falls_back_to_configured_when_chunks_carry_none():
    streamed = list(_adapter([_chunk(content="答案")]).stream([{"role": "user", "content": "hi"}]))[
        -1
    ].result

    assert streamed.model == "configured-model"
