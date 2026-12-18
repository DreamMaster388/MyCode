"""运行用量类型的契约：三种输入语义、缓存可用性合并、对外字段与实例独立性。"""

from agents.agent.run import RunUsage


def _usage(input_tokens=0, output_tokens=0, cached_tokens=0, available=True, *, with_cache=True):
    payload = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }
    if with_cache:
        payload["cache_hit_tokens"] = cached_tokens
        payload["cache_hit_available"] = available
    return payload


def test_no_call_is_skipped_and_leaves_markers_untouched():
    usage = RunUsage()
    usage.record(_usage(10, 2, 3))
    usage.record(None)

    assert usage.input_tokens == 10
    assert usage.output_tokens == 2
    assert usage.total_tokens == 12
    assert usage.cached_tokens == 3
    assert usage.cache_hit_available is True


def test_call_without_usage_counts_zero_and_marks_cache_unavailable():
    usage = RunUsage()
    usage.record({})

    assert usage.input_tokens == 0
    assert usage.output_tokens == 0
    assert usage.total_tokens == 0
    assert usage.cached_tokens == 0
    assert usage.cache_hit_available is False


def test_accumulates_totals_from_vendor_field():
    usage = RunUsage()
    usage.record({**_usage(100, 20, 40), "total_tokens": 999})
    usage.record(_usage(50, 10, 0))

    assert usage.input_tokens == 150
    assert usage.output_tokens == 30
    assert usage.total_tokens == 1059
    assert usage.cached_tokens == 40
    assert usage.cache_hit_available is True


def test_missing_cache_fields_mark_cache_unavailable():
    usage = RunUsage()
    usage.record(_usage(100, 20, with_cache=False))

    assert usage.input_tokens == 100
    assert usage.cached_tokens == 0
    assert usage.cache_hit_available is False


def test_one_round_without_cache_support_marks_whole_run_unavailable():
    usage = RunUsage()
    usage.record(_usage(100, 20, 40, available=True))
    usage.record(_usage(50, 10, 0, available=False))

    assert usage.cache_hit_available is False


def test_cache_unavailable_before_any_recorded_usage():
    assert RunUsage().cache_hit_available is False


def test_instances_are_independent():
    first = RunUsage()
    second = RunUsage()
    first.record(_usage(10, 1, 2))

    assert second.input_tokens == 0
    assert second.total_tokens == 0
    assert second.cached_tokens == 0
    assert second.cache_hit_available is False


def test_only_five_totals_are_public():
    public = {name for name in dir(RunUsage()) if not name.startswith("_")}
    assert public >= {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cached_tokens",
        "cache_hit_available",
    }
    assert public <= {
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cached_tokens",
        "cache_hit_available",
        "record",
    }
