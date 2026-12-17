"""行为基线：只通过仅测试用 CLI 入口观察模型请求。"""

from __future__ import annotations

import difflib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIO_DIR = REPO_ROOT / "baseline" / "scenarios"
GOLDEN_DIR = REPO_ROOT / "baseline" / "goldens"
SCENARIOS = sorted(SCENARIO_DIR.glob("*.yaml"))


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _assert_same(actual: Any, expected: Any, scenario_name: str) -> None:
    if actual == expected:
        return
    if not isinstance(actual, dict) or not isinstance(expected, dict):
        pytest.fail(
            f"{scenario_name}: 记录结构不一致\n实际:\n{_pretty(actual)[:4000]}"
        )
    actual_requests = actual.get("requests")
    expected_requests = expected.get("requests")
    if not isinstance(actual_requests, list) or not isinstance(expected_requests, list):
        pytest.fail(
            f"{scenario_name}: 黄金记录缺少 requests 列表\n实际:\n{_pretty(actual)[:4000]}"
        )
    if len(actual_requests) != len(expected_requests):
        pytest.fail(
            f"{scenario_name}: 模型请求数量不一致，"
            f"期望 {len(expected_requests)}，实际 {len(actual_requests)}"
        )
    for index, (actual_body, expected_body) in enumerate(
        zip(actual_requests, expected_requests), start=1
    ):
        if actual_body == expected_body:
            continue
        diff = "\n".join(
            difflib.unified_diff(
                _pretty(expected_body).splitlines(),
                _pretty(actual_body).splitlines(),
                fromfile=f"golden request {index}",
                tofile=f"actual request {index}",
                lineterm="",
            )
        )
        pytest.fail(
            f"{scenario_name}: 第 {index} 个模型请求 body 不一致\n{diff[:8000]}"
        )
    pytest.fail(
        f"{scenario_name}: 黄金记录顶层结构不一致\n实际:\n{_pretty(actual)[:4000]}"
    )


def test_behavior_baseline_has_scenarios() -> None:
    assert SCENARIOS, "baseline/scenarios 下没有任何场景"


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda path: path.stem)
def test_behavior_baseline(scenario: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "baseline", "run", str(scenario)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert completed.returncode == 0, (
        f"{scenario.stem} 运行失败，退出码 {completed.returncode}\n"
        f"stdout:\n{completed.stdout[-2000:]}\n"
        f"stderr:\n{completed.stderr[-4000:]}"
    )
    actual = json.loads(completed.stdout)
    golden_path = GOLDEN_DIR / f"{scenario.stem}.json"
    assert golden_path.exists(), (
        f"{scenario.stem} 缺少黄金记录；确认要冻结后运行 "
        f"python -m baseline record {scenario}"
    )
    expected = json.loads(golden_path.read_text(encoding="utf-8"))
    _assert_same(actual, expected, scenario.stem)

