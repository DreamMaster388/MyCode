"""基线入口：run 输出规范化请求序列，record 显式重录黄金记录。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from .agent_runner import execute_scenario
from .errors import BaselineError
from .scenario import ScenarioError, load_scenario


def golden_path(scenario_path: Path) -> Path:
    return scenario_path.resolve().parent.parent / "goldens" / f"{scenario_path.stem}.json"


def _execute(scenario_path: Path) -> dict[str, Any]:
    scenario = load_scenario(scenario_path)
    return execute_scenario(scenario)


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m baseline")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="运行一个场景并打印规范化请求")
    run_parser.add_argument("scenario")

    record_parser = subparsers.add_parser(
        "record", help="运行场景并显式重录黄金记录"
    )
    record_parser.add_argument("scenarios", nargs="+")

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            payload = _execute(Path(args.scenario))
            sys.stdout.write(_dump(payload))
            return 0
        if args.command == "record":
            for raw_path in args.scenarios:
                scenario_path = Path(raw_path)
                payload = _execute(scenario_path)
                target = golden_path(scenario_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(_dump(payload), encoding="utf-8")
                print(f"已重录黄金记录: {target}")
            return 0
    except (ScenarioError, BaselineError) as exc:
        print(f"基线运行失败: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

