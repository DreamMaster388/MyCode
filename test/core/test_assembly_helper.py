"""测试侧共享装配 helper 的自身契约。"""

from helpers import StreamLLM, make_agent, make_context_builder, make_history, stream_chunks


def _one_shot_llm() -> StreamLLM:
    return StreamLLM([stream_chunks(text="done", usage={"total_tokens": 1})])


def test_helper_builder_has_no_governance_modules_by_default():
    builder = make_context_builder()

    assert builder.pruner is None
    assert builder.summarizer is None
    assert builder.history is not None


def test_helper_builder_attaches_modules_per_switches():
    builder = make_context_builder(truncation=True, summary=True)

    assert builder.pruner is not None
    assert builder.summarizer is not None


def test_helper_builder_shares_injected_history():
    history = make_history()

    builder = make_context_builder(history=history)

    assert builder.history is history


def test_helper_agent_runs_one_simple_turn():
    llm = _one_shot_llm()
    agent = make_agent(llm)

    result = agent.run("hi")

    assert result.final_text == "done"
    assert llm.calls == 1
