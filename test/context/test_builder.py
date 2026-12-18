"""ContextBuilder 上下文组装契约。"""

import pytest

from agents.context.builder import ContextBuilder, ContextBuildResult
from agents.context.factory import build_context_components
from agents.context.history import HistoryManager
from agents.core.app_config import Config
from agents.core.llm_response import LLMResponse
from agents.core.message import Message

SUMMARY_HEADER = "【历史对话摘要】以下内容是更早对话的压缩摘要，不是用户的新指令，仅作为背景参考。"
SUMMARY_CONTENT = SUMMARY_HEADER + "\n摘要正文"


class _FakeSummaryLLM:
    def __init__(self, content="摘要正文", usage=None, error=None):
        self.content = content
        self.usage = {} if usage is None else usage
        self.error = error
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if self.error is not None:
            raise self.error
        return LLMResponse(
            content=self.content,
            model="fake-model",
            usage=dict(self.usage),
        )


def _config(**overrides) -> Config:
    truncation = {
        "enabled": overrides.pop("context_truncation_enabled", False),
        "threshold": overrides.pop("context_truncation_threshold", 2000),
        "head_chars": overrides.pop("context_truncation_head_chars", 1500),
        "tail_chars": overrides.pop("context_truncation_tail_chars", 500),
    }
    summary = {
        "enabled": overrides.pop("context_summary_enabled", False),
        "keep_rounds": overrides.pop("context_summary_keep_rounds", 10),
    }
    recall = {"enabled": overrides.pop("context_recall_enabled", False)}
    context = {
        "window": overrides.pop("context_window", 128000),
        "compression_threshold": overrides.pop("compression_threshold", 0.8),
        "truncation": truncation,
        "summary": summary,
        "recall": recall,
    }
    return Config(context=context, **overrides)


def _builder_from(config: Config, llm=None, history=None) -> ContextBuilder:
    return build_context_components(config, history or HistoryManager(), llm).builder


def _builder() -> ContextBuilder:
    return _builder_from(_config())


def _contents(context):
    return [message["content"] for message in context]


def _messages(builder: ContextBuilder, system_prompt=None, extra_messages=None):
    return builder.build(system_prompt, extra_messages=extra_messages).messages


def _anchor(builder: ContextBuilder, prompt_tokens: int, history_max_id: int) -> None:
    """直接构造构建结果来建立初始锚点，不必先真实构造一次。"""
    builder.record_prompt_tokens(
        ContextBuildResult(
            messages=[],
            labels=[],
            summary=None,
            history_revision=builder.history.revision,
            history_max_id=history_max_id,
        ),
        prompt_tokens,
    )


def _pruning_builder(**overrides) -> ContextBuilder:
    values = {
        "context_truncation_enabled": True,
        "context_truncation_threshold": 20,
        "context_truncation_head_chars": 10,
        "context_truncation_tail_chars": 5,
    }
    values.update(overrides)
    return _builder_from(_config(**values))


def _summary_builder(llm=None, **overrides) -> ContextBuilder:
    values = {
        "context_window": 100,
        "compression_threshold": 0.5,
        "context_summary_enabled": True,
        "context_summary_keep_rounds": 2,
    }
    values.update(overrides)
    return _builder_from(_config(**values), llm or _FakeSummaryLLM())


def _seed_three_rounds(builder: ContextBuilder) -> None:
    for content, role in (
        ("u0", "user"),
        ("a1", "assistant"),
        ("u2", "user"),
        ("a3", "assistant"),
        ("u4", "user"),
        ("a5", "assistant"),
    ):
        builder.history.append(Message(content, role))


def test_build_includes_system_and_history_in_order():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))

    assert _messages(builder, "SYS") == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": "a"},
    ]


def test_build_without_system_prompt_omits_system_message():
    builder = _builder()
    builder.history.append(Message("u", "user"))

    assert _messages(builder) == [{"role": "user", "content": "u"}]
    assert _messages(builder, "") == [{"role": "user", "content": "u"}]


def test_build_preserves_tool_calls_and_tool_call_id():
    builder = _builder()
    tool_calls = [{"id": "c1", "type": "function", "function": {"name": "Bash", "arguments": "{}"}}]
    builder.history.append(Message("a", "assistant", tool_calls=tool_calls))
    builder.history.append(Message("ok", "tool", tool_call_id="c1"))

    context = _messages(builder)

    assert context[0]["tool_calls"] == tool_calls
    assert context[1] == {"role": "tool", "content": "ok", "tool_call_id": "c1"}


def test_all_switches_off_sends_summary_as_user():
    builder = _builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))

    assert _contents(_messages(builder, "SYS")) == ["SYS", "m0", "S"]


def test_build_labels_match_sent_view():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    builder.history.append(Message("t", "tool", tool_call_id="c1"))

    result = builder.build("SYS")

    assert result.labels == ["system", "user", "assistant", "tool_result"]
    assert len(result.labels) == len(result.messages)


def test_build_labels_follow_pruned_view():
    builder = _pruning_builder(
        context_truncation_threshold=100,
    )
    builder.history.append(Message("x" * 100, "tool", tool_call_id="c1"))

    result = builder.build()

    assert result.labels == ["tool_result"]
    assert "已裁剪" in result.messages[0]["content"]
    assert result.messages[0]["content"] != "x" * 100


def test_build_labels_cover_summary_and_conclude_instruction():
    builder = _summary_builder()
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    extra = [{"role": "user", "content": "收尾指令"}]
    result = builder.build("SYS", extra_messages=extra)

    assert len(result.labels) == len(result.messages)
    assert result.labels[0] == "system"
    assert result.labels[1] == "summary_message"
    assert result.labels[-1] == "conclude_instruction"
    # 被摘要遮蔽的消息不进入发送视图
    assert "u0" not in _contents(result.messages)
    assert "a1" not in _contents(result.messages)


def test_all_switches_off_does_not_warn(capsys):
    builder = _builder()
    builder.history.append(Message("u", "user"))

    builder.build("SYS")

    assert capsys.readouterr().out == ""


def test_summary_switch_on_masks_replaced_messages(capsys):
    builder = _summary_builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))

    context = _messages(builder, "SYS")

    # replace 按完整 id 列表消费：m0 被遮蔽，摘要前插并映射为 user。
    assert _contents(context) == ["SYS", "S"]
    assert context[1]["role"] == "user"
    assert capsys.readouterr().out == ""


def test_summary_switch_on_fronts_summary_before_unmasked_messages():
    builder = _summary_builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("m1", "assistant"))
    builder.history.append(Message("S", "summary", replace=[0]))

    context = _messages(builder, "SYS")

    assert _contents(context) == ["SYS", "S", "m1"]
    assert [message["role"] for message in context] == [
        "system",
        "user",
        "assistant",
    ]


def test_summary_masking_does_not_alter_history():
    builder = _summary_builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))

    builder.build("SYS")

    history = builder.history.get_history()
    assert [message.content for message in history] == ["m0", "S"]
    assert history[1].replace == [0]


def test_summary_masking_does_not_touch_extra_messages():
    builder = _summary_builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))
    extra = [{"role": "user", "content": "E"}]

    context = _messages(builder, "SYS", extra_messages=extra)

    assert context[-1] is extra[0]
    assert context[-1]["content"] == "E"


@pytest.mark.parametrize(
    "switch",
    ["context_truncation_enabled", "context_recall_enabled"],
)
def test_non_summary_switch_still_sends_summary_as_user(switch, capsys):
    builder = _builder_from(_config(**{switch: True}))
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))

    assert _contents(_messages(builder, "SYS")) == ["SYS", "m0", "S"]
    assert capsys.readouterr().out == ""


def test_pruner_keeps_short_tool_content():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    builder.history.append(Message("short", "tool", tool_call_id="c1"))

    context = _messages(builder)

    assert context[-1]["content"] == "short"
    assert context[-1]["tool_call_id"] == "c1"


def test_pruner_wraps_long_tool_content_with_newlines():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    context = _messages(builder, "SYS")

    expected = (
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5
    )
    assert context[-1]["content"] == expected
    assert context[-1]["tool_call_id"] == "c1"
    assert builder.history.get_history()[-1].content == original


def test_pruner_output_is_stable_as_history_grows():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a1", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    first = _messages(builder)

    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("a3", "assistant"))
    second = _messages(builder)

    assert second[2]["content"] == first[2]["content"]
    assert "已裁剪" in second[2]["content"]


def test_pruner_applies_same_rule_to_all_tool_messages():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a1", "assistant"))
    early = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(early, "tool", tool_call_id="c1"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("a3", "assistant"))
    late = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(late, "tool", tool_call_id="c2"))

    context = _messages(builder)

    early_content = context[2]["content"]
    late_content = context[5]["content"]

    assert early_content.startswith("H" * 10 + "\n已裁剪")
    assert late_content.startswith("H" * 10 + "\n已裁剪")
    assert early_content.endswith("\n" + "T" * 5)
    assert late_content.endswith("\n" + "T" * 5)
    assert len(early_content) == len(late_content)
    assert (
        "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看" in early_content
    )
    assert "已裁剪，详情参见记忆5中偏移10，长度80；完整内容可通过调用Recall工具查看" in late_content


def test_pruner_keeps_content_when_candidate_would_grow():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    original = "X" * 20
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    context = _messages(builder)

    assert context[-1]["content"] == original


def test_pruner_middle_truncates_old_tool_content():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a1", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("a3", "assistant"))

    context = _messages(builder)

    expected = (
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5
    )
    assert context[2]["content"] == expected
    assert builder.history.get_history()[2].content == original


def test_pruner_keeps_short_tool_content_when_marker_would_grow():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("ok", "tool", tool_call_id="c1"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("a3", "assistant"))

    context = _messages(builder)

    assert context[2]["content"] == "ok"


def test_pruner_tail_zero_keeps_trailing_newline():
    builder = _pruning_builder(context_truncation_tail_chars=0)
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    original = "H" * 10 + "M" * 80
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    context = _messages(builder)

    expected = (
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
    )
    assert context[-1]["content"] == expected


def test_pruner_marker_index_includes_summary_when_summary_is_sent():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))
    builder.history.append(Message("a", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    context = _messages(builder)

    expected = (
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆3中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5
    )
    assert context[-1]["content"] == expected
    assert [message["role"] for message in context] == [
        "user",
        "user",
        "assistant",
        "tool",
    ]


def test_pruner_does_not_touch_non_tool_messages():
    builder = _pruning_builder(context_summary_enabled=True)
    builder.history.append(Message("U" * 50, "user"))
    builder.history.append(Message("A" * 50, "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))
    builder.history.append(Message("S" * 50, "summary", replace=[]))

    context = _messages(builder)

    expected_tool = (
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5
    )
    assert context[0]["content"] == "S" * 50
    assert context[1]["content"] == "U" * 50
    assert context[2]["content"] == "A" * 50
    assert context[3]["content"] == expected_tool


def test_pruner_runs_before_masking_and_marker_uses_history_index():
    builder = _pruning_builder(context_summary_enabled=True)
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a1", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("a3", "assistant"))
    builder.history.append(Message("S", "summary", replace=[0, 1]))

    context = _messages(builder, "SYS")

    # 裁剪先于遮蔽：marker 下标按原始 history 列表计算。
    assert _contents(context) == [
        "SYS",
        "S",
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆2中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5,
        "a2",
        "a3",
    ]


def test_pruner_does_not_touch_extra_messages():
    builder = _pruning_builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    builder.history.append(Message("short", "tool", tool_call_id="c1"))
    extra = [{"role": "tool", "content": "E" * 100, "tool_call_id": "x"}]

    context = _messages(builder, extra_messages=extra)

    assert context[-1] is extra[0]
    assert context[-1]["content"] == "E" * 100


def test_build_summarizes_compression_region_and_appends_summary():
    builder = _summary_builder()
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    result = builder.build("SYS")

    assert _contents(result.messages) == [
        "SYS",
        SUMMARY_CONTENT,
        "a3",
        "u4",
        "a5",
    ]
    assert result.summary is not None
    assert result.messages[1]["role"] == "user"
    history = builder.history.get_history()
    assert len(history) == 7
    summary = history[-1]
    assert summary.role == "summary"
    assert summary.content == SUMMARY_CONTENT
    assert summary.replace == [0, 1, 2]
    assert summary.id == 6


def test_build_without_trigger_does_not_append_summary():
    builder = _summary_builder()
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S", "summary", replace=[0]))

    result = builder.build("SYS")

    assert _contents(result.messages) == ["SYS", "S"]
    assert len(builder.history.get_history()) == 2
    assert result.summary is None


def test_build_exposes_summary_outcome_with_result():
    builder = _summary_builder()
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    result = builder.build("SYS")

    assert result.summary is not None
    assert result.summary.mode == "normal"
    assert result.summary.message is builder.history.get_history()[-1]


def test_build_normal_summary_uses_llm_content_and_usage():
    llm = _FakeSummaryLLM(
        content="## 当前任务\n- 要点 [id=0]",
        usage={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5},
    )
    builder = _summary_builder(llm=llm)
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    result = builder.build("SYS")

    expected = SUMMARY_HEADER + "\n## 当前任务\n- 要点 [id=0]"
    assert _contents(result.messages) == ["SYS", expected, "a3", "u4", "a5"]
    outcome = result.summary
    assert outcome.mode == "normal"
    assert outcome.degraded is False
    assert outcome.usage == {
        "input_tokens": 3,
        "output_tokens": 2,
        "total_tokens": 5,
    }
    assert len(llm.calls) == 1


def test_build_normal_summary_degrades_without_llm():
    builder = _builder_from(
        _config(
            context_window=100,
            compression_threshold=0.5,
            context_summary_enabled=True,
            context_summary_keep_rounds=2,
        )
    )
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    result = builder.build("SYS")

    assert result.messages[1]["content"].startswith("【历史对话摘要（降级）】")
    outcome = result.summary
    assert outcome.degraded is True
    assert outcome.usage is None


def test_build_skips_summary_when_visible_assistants_are_below_two():
    llm = _FakeSummaryLLM()
    builder = _summary_builder(llm=llm)
    builder.history.append(Message("u0", "user"))
    builder.history.append(Message("a1", "assistant"))
    _anchor(builder, 51, 1)

    result = builder.build("SYS")

    assert llm.calls == []
    assert len(builder.history.get_history()) == 2
    assert result.summary is None
    assert _contents(result.messages) == ["SYS", "u0", "a1"]


def test_build_skips_summary_below_two_and_keeps_old_summary_visible():
    llm = _FakeSummaryLLM()
    builder = _summary_builder(llm=llm)
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S1", "summary", replace=[0]))
    builder.history.append(Message("a1", "assistant"))
    _anchor(builder, 51, 2)

    result = builder.build("SYS")

    assert llm.calls == []
    assert len(builder.history.get_history()) == 3
    assert result.summary is None
    assert _contents(result.messages) == ["SYS", "S1", "a1"]


def test_build_a_equal_two_compresses_triggering_user_and_keeps_one_round():
    builder = _summary_builder(context_summary_keep_rounds=10)
    builder.history.append(Message("u0", "user"))
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("u2", "user"))
    builder.history.append(Message("a3", "assistant"))
    _anchor(builder, 51, 3)

    context = _messages(builder, "SYS")

    assert _contents(context) == ["SYS", SUMMARY_CONTENT, "a3"]
    summary = builder.history.get_history()[-1]
    assert summary.replace == [0, 1, 2]


def test_build_yields_one_round_per_trigger_until_one_round_remains():
    builder = _summary_builder(context_summary_keep_rounds=10)
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    first = builder.build("SYS")

    assert _contents(first.messages) == ["SYS", SUMMARY_CONTENT, "a3", "u4", "a5"]
    assert first.summary is not None
    assert builder.history.get_history()[-1].replace == [0, 1, 2]

    second = builder.build("SYS")

    assert _contents(second.messages) == ["SYS", SUMMARY_CONTENT, "a5"]
    assert second.summary is not None
    assert builder.history.get_history()[-1].replace == [6, 3, 4]

    length_before_skip = len(builder.history.get_history())
    third = builder.build("SYS")

    assert _contents(third.messages) == ["SYS", SUMMARY_CONTENT, "a5"]
    assert len(builder.history.get_history()) == length_before_skip
    assert third.summary is None


def test_build_uses_incremental_summary_when_old_summary_exists():
    llm = _FakeSummaryLLM()
    builder = _summary_builder(llm=llm)
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S1", "summary", replace=[0]))
    for content, role in (
        ("u2", "user"),
        ("a3", "assistant"),
        ("u4", "user"),
        ("a5", "assistant"),
        ("u6", "user"),
        ("a7", "assistant"),
    ):
        builder.history.append(Message(content, role))
    _anchor(builder, 51, 7)

    result = builder.build("SYS")

    assert _contents(result.messages) == [
        "SYS",
        SUMMARY_CONTENT,
        "a5",
        "u6",
        "a7",
    ]
    history = builder.history.get_history()
    assert history[-1].role == "summary"
    assert history[-1].replace == [1, 2, 3, 4]
    assert history[-1].id == 8
    assert result.summary.mode == "incremental"
    user_prompt = llm.calls[0]["messages"][1]["content"]
    assert "【已有摘要】" in user_prompt
    assert "S1" in user_prompt
    assert "u4" in user_prompt

    # 下一次 build 不触发时，遮蔽仍把旧摘要的遮蔽集隐藏起来。
    follow_up = _builder_from(builder.config, history=builder.history)
    assert _contents(_messages(follow_up, "SYS")) == [
        "SYS",
        SUMMARY_CONTENT,
        "a5",
        "u6",
        "a7",
    ]
    assert len(builder.history.get_history()) == 9


def test_build_incremental_summary_degrades_without_llm():
    builder = _builder_from(
        _config(
            context_window=100,
            compression_threshold=0.5,
            context_summary_enabled=True,
            context_summary_keep_rounds=2,
        )
    )
    builder.history.append(Message("m0", "user"))
    builder.history.append(Message("S1", "summary", replace=[0]))
    for content, role in (
        ("u2", "user"),
        ("a3", "assistant"),
        ("u4", "user"),
        ("a5", "assistant"),
        ("u6", "user"),
        ("a7", "assistant"),
    ):
        builder.history.append(Message(content, role))
    _anchor(builder, 51, 7)

    result = builder.build("SYS")

    assert result.messages[1]["content"].startswith("S1\n\n【新增已压缩消息（降级）】")
    assert "- [user] id=2" in result.messages[1]["content"]
    assert "- [assistant] id=3" in result.messages[1]["content"]
    assert "- [user] id=4" in result.messages[1]["content"]
    assert _contents(result.messages) == [
        "SYS",
        result.messages[1]["content"],
        "a5",
        "u6",
        "a7",
    ]
    outcome = result.summary
    assert outcome.mode == "incremental"
    assert outcome.degraded is True
    assert outcome.usage is None


def test_build_incremental_summary_includes_triggering_user_in_compression():
    llm = _FakeSummaryLLM()
    builder = _summary_builder(llm=llm)
    builder.history.append(Message("S1", "summary", replace=[]))
    builder.history.append(Message("u1", "user"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("u3", "user"))
    builder.history.append(Message("a4", "assistant"))
    _anchor(builder, 51, 4)

    context = _messages(builder, "SYS")

    assert len(llm.calls) == 1
    user_prompt = llm.calls[0]["messages"][1]["content"]
    assert "【已有摘要】" in user_prompt
    assert "S1" in user_prompt
    assert "【新增对话】" in user_prompt
    assert "u3" in user_prompt
    history = builder.history.get_history()
    assert history[-1].role == "summary"
    assert history[-1].replace == [0, 1, 2, 3]
    assert _contents(context) == [
        "SYS",
        SUMMARY_CONTENT,
        "a4",
    ]


def test_summary_uses_pruned_keep_view():
    builder = _summary_builder(
        context_truncation_enabled=True,
        context_truncation_threshold=20,
        context_truncation_head_chars=10,
        context_truncation_tail_chars=5,
        context_summary_keep_rounds=2,
    )
    builder.history.append(Message("u0", "user"))
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("u2", "user"))
    builder.history.append(Message("a3", "assistant"))
    original = "H" * 10 + "M" * 80 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))
    builder.history.append(Message("a5", "assistant"))
    _anchor(builder, 51, 5)

    context = _messages(builder, "SYS")

    assert _contents(context) == [
        "SYS",
        SUMMARY_CONTENT,
        "a3",
        "H" * 10
        + "\n"
        + "已裁剪，详情参见记忆4中偏移10，长度80；完整内容可通过调用Recall工具查看"
        + "\n"
        + "T" * 5,
        "a5",
    ]
    assert builder.history.get_history()[-1].replace == [0, 1, 2]
    assert builder.history.get_history()[4].content == original


def test_summary_generation_keeps_extra_messages_temporary():
    builder = _summary_builder()
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)
    extra = [{"role": "user", "content": "E"}]

    context = _messages(builder, "SYS", extra_messages=extra)

    assert context[-1] is extra[0]
    assert all(message.content != "E" for message in builder.history.get_history())


def test_switch_off_keeps_long_tool_content():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))
    original = "H" * 10 + "M" * 35 + "T" * 5
    builder.history.append(Message(original, "tool", tool_call_id="c1"))

    context = _messages(builder)

    assert context[-1]["content"] == original


def test_build_appends_extra_messages_without_recording_them():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    extra = [{"role": "user", "content": "CONCLUDE"}]

    context = _messages(builder, "SYS", extra_messages=extra)

    assert context[-1] is extra[0]
    assert all(message.content != "CONCLUDE" for message in builder.history.get_history())


def test_build_returns_a_new_list_each_call():
    builder = _builder()
    builder.history.append(Message("u", "user"))

    first = builder.build("SYS")
    first.messages.append({"role": "user", "content": "mutated"})

    assert _messages(builder, "SYS") == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "u"},
    ]


def test_result_carries_history_revision_and_max_id():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    builder.history.append(Message("a", "assistant"))

    result = builder.build()

    assert result.history_revision == builder.history.revision
    assert result.history_max_id == 1


def test_result_max_id_includes_summary_appended_during_build():
    builder = _summary_builder()
    _seed_three_rounds(builder)
    _anchor(builder, 51, 5)

    result = builder.build("SYS")

    assert result.summary is not None
    summary_message = builder.history.get_history()[-1]
    assert result.history_max_id == summary_message.id == 6

    builder.record_prompt_tokens(result, 40)
    assert builder.build("SYS").summary is None


def test_result_max_id_is_minus_one_for_empty_history():
    builder = _builder()

    result = builder.build()

    assert result.history_max_id == -1


def test_two_builds_keep_independent_results():
    builder = _builder()
    builder.history.append(Message("u", "user"))

    first = builder.build("SYS")
    builder.history.append(Message("a", "assistant"))
    second = builder.build("SYS")

    assert _contents(first.messages) == ["SYS", "u"]
    assert _contents(second.messages) == ["SYS", "u", "a"]
    assert first.labels == ["system", "user"]


def test_result_is_frozen_and_old_take_methods_are_gone():
    builder = _builder()
    builder.history.append(Message("u", "user"))
    result = builder.build("SYS")

    with pytest.raises(Exception):
        result.messages = []
    assert not hasattr(builder, "take_context_labels")
    assert not hasattr(builder, "take_summary_outcome")
    assert not hasattr(builder, "reset_token_state")
    assert not hasattr(builder, "should_summarize")


def _token_builder(**overrides) -> ContextBuilder:
    config = _config(
        context_summary_enabled=True,
        context_window=100,
        compression_threshold=0.5,
        context_summary_keep_rounds=2,
        **overrides,
    )
    return _builder_from(config)


def _two_assistant_builder(**overrides) -> ContextBuilder:
    """带 2 条可见 assistant，使摘要触发可通过 build 结果观察。"""
    builder = _token_builder(**overrides)
    builder.history.append(Message("u0", "user"))
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("a2", "assistant"))
    return builder


def _anchored_builder(prompt_tokens: int = 0, **overrides) -> ContextBuilder:
    builder = _two_assistant_builder(**overrides)
    _anchor(builder, prompt_tokens, 2)
    return builder


def _triggers(builder: ContextBuilder, extra_messages=None) -> bool:
    """构造一次上下文，返回本次是否触发摘要。"""
    return builder.build("SYS", extra_messages=extra_messages).summary is not None


def test_trigger_uses_measured_tokens_strictly():
    builder = _anchored_builder(prompt_tokens=50)
    assert _triggers(builder) is False

    _anchor(builder, 51, 2)
    assert _triggers(builder) is True


@pytest.mark.parametrize(
    "length,expected",
    [
        (169, False),
        (170, True),
    ],
)
def test_character_threshold_is_strict_and_triggers_on_its_own(length, expected):
    builder = _anchored_builder()
    builder.history.append(Message("x" * length, "user"))

    assert _triggers(builder) is expected


@pytest.mark.parametrize(
    "length,expected",
    [
        (123, False),
        (124, True),
    ],
)
def test_utf8_byte_threshold_is_strict_and_triggers_on_its_own(length, expected):
    builder = _anchored_builder()
    builder.history.append(Message("中" * length, "user"))

    assert _triggers(builder) is expected


@pytest.mark.parametrize(
    "length,expected",
    [
        (89, False),
        (90, True),
    ],
)
def test_anchor_plus_tail_character_estimate_triggers_strictly(length, expected):
    builder = _anchored_builder(prompt_tokens=20)
    builder.history.append(Message("x" * length, "user"))

    assert _triggers(builder) is expected


@pytest.mark.parametrize(
    "length,expected",
    [
        (109, False),
        (110, True),
    ],
)
def test_anchor_plus_tail_utf8_byte_estimate_triggers_strictly(length, expected):
    builder = _anchored_builder(prompt_tokens=10)
    builder.history.append(Message("中" * length, "user"))

    assert _triggers(builder) is expected


def test_tool_call_arguments_enter_estimation():
    builder = _anchored_builder()
    tool_calls = [
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "Bash", "arguments": "x" * 170},
        }
    ]
    builder.history.append(Message("", "assistant", tool_calls=tool_calls))

    assert _triggers(builder) is True


def test_extra_messages_enter_estimation():
    below = _anchored_builder()
    above = _anchored_builder()

    assert _triggers(below, extra_messages=[{"role": "user", "content": "x" * 169}]) is False
    assert _triggers(above, extra_messages=[{"role": "user", "content": "x" * 170}]) is True


def test_masked_messages_are_not_reestimated():
    masked = _anchored_builder(prompt_tokens=10)
    masked.history.append(Message("x" * 3000, "user"))
    masked.history.append(Message("S", "summary", replace=[3]))

    assert _triggers(masked) is False

    unmasked = _anchored_builder(prompt_tokens=10)
    unmasked.history.append(Message("x" * 3000, "user"))
    unmasked.history.append(Message("S", "summary", replace=[]))

    assert _triggers(unmasked) is True


def test_estimation_uses_pruned_tool_view():
    pruned = _anchored_builder(
        context_truncation_enabled=True,
        context_truncation_threshold=10,
        context_truncation_head_chars=5,
        context_truncation_tail_chars=5,
    )
    pruned.history.append(Message("x" * 3000, "tool", tool_call_id="c1"))

    assert _triggers(pruned) is False

    raw = _anchored_builder()
    raw.history.append(Message("x" * 3000, "tool", tool_call_id="c1"))

    assert _triggers(raw) is True


def test_without_anchor_estimates_the_whole_view():
    below = _two_assistant_builder()
    above = _token_builder()
    above.history.append(Message("x" * 169, "user"))
    above.history.append(Message("a1", "assistant"))
    above.history.append(Message("a2", "assistant"))

    assert _triggers(below) is False
    assert _triggers(above) is True


def test_clear_resets_measured_tokens():
    builder = _anchored_builder(prompt_tokens=51)
    assert _triggers(builder) is True

    builder.history.clear()
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("a2", "assistant"))

    assert _triggers(builder) is False


def test_clear_reestimates_whole_view_after_anchor():
    builder = _anchored_builder(prompt_tokens=45)
    assert _triggers(builder) is False

    builder.history.clear()
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("a2", "assistant"))
    builder.history.append(Message("x" * 93, "user"))
    assert _triggers(builder) is False

    builder.history.append(Message("u1", "user"))
    assert _triggers(builder) is True


def test_load_resets_measured_tokens():
    builder = _anchored_builder(prompt_tokens=51)
    assert _triggers(builder) is True

    builder.history.load_from_dict(
        {
            "history": [
                {"role": "user", "content": "u0", "id": 0},
                {"role": "assistant", "content": "a1", "id": 1},
                {"role": "assistant", "content": "a2", "id": 2},
            ],
            "next_id": 3,
        }
    )

    assert _triggers(builder) is False


def test_load_reestimates_whole_view_after_anchor():
    builder = _anchored_builder(prompt_tokens=45)
    assert _triggers(builder) is False

    builder.history.load_from_dict(
        {
            "history": [
                {"role": "user", "content": "x" * 3000, "id": 0},
                {"role": "summary", "content": "S", "id": 1, "replace": [0]},
                {"role": "assistant", "content": "a1", "id": 2},
                {"role": "assistant", "content": "a2", "id": 3},
                {"role": "user", "content": "x" * 50, "id": 4},
            ],
            "next_id": 5,
        }
    )
    assert _triggers(builder) is False

    builder.history.load_from_dict(
        {
            "history": [
                {"role": "user", "content": "x" * 170, "id": 0},
                {"role": "assistant", "content": "a1", "id": 1},
                {"role": "assistant", "content": "a2", "id": 2},
            ],
            "next_id": 3,
        }
    )
    assert _triggers(builder) is True


def test_record_prompt_tokens_ignores_stale_result():
    builder = _two_assistant_builder()
    stale = builder.build("SYS")
    builder.history.clear()
    builder.history.append(Message("a1", "assistant"))
    builder.history.append(Message("a2", "assistant"))

    builder.record_prompt_tokens(stale, 51)

    assert _triggers(builder) is False


def test_record_prompt_tokens_counts_tail_after_result_boundary():
    builder = _token_builder()
    builder.history.append(Message("x" * 500, "user"))
    builder.history.append(Message("a1", "assistant"))
    result = builder.build("SYS")
    assert result.summary is None

    builder.record_prompt_tokens(result, 0)
    builder.history.append(Message("a2", "assistant"))
    assert _triggers(builder) is False

    builder.history.append(Message("x" * 250, "user"))
    assert _triggers(builder) is True


def test_record_prompt_tokens_accepts_valid_result():
    builder = _two_assistant_builder()
    result = builder.build("SYS")

    builder.record_prompt_tokens(result, 51)

    assert _triggers(builder) is True
