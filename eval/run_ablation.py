"""单臂消融实验入口：配置驱动、生成、官方判分、续跑。

一次调用只处理一个 YAML / 一个 arm；不生成跨 arm 汇总。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .ablation_config import AblationConfig, AblationConfigError, load_ablation_config
from .container_runner import DEFAULT_MODEL_NAME, run_instance
from .swebench_io import load_instances
from .usage_summary import empty_context_usage

DEFAULT_OUTPUT_ROOT = Path("eval/ablations")
DEFAULT_GRADING_TIMEOUT = 1800
_SWEBENCH_MODULE = "swebench.harness.run_evaluation"


class AblationError(RuntimeError):
    """单臂实验无法继续（配置指纹、产物、判分等）。"""


@dataclass(frozen=True)
class GradingResult:
    status: str
    report_path: Optional[Path]
    command: List[str]


@dataclass(frozen=True)
class RunResult:
    arm_dir: Path
    records: List[Dict[str, Any]]
    predictions_path: Path
    diagnostics_path: Path
    run_meta_path: Path
    grading: Optional[GradingResult]


def run_ablation(
    config: AblationConfig,
    *,
    output_root: Path = DEFAULT_OUTPUT_ROOT,
    instances: Optional[Iterable[Dict[str, Any]]] = None,
    force: bool = False,
    skip_grading: bool = False,
    swebench_python: Optional[str] = None,
    grading_timeout: int = DEFAULT_GRADING_TIMEOUT,
) -> RunResult:
    """跑完一个 arm 的生成与判分，落固定布局的原始产物。"""
    with _silence():
        selected = _select_instances(config, instances)
    sample_ids = [inst["instance_id"] for inst in selected]
    fingerprint = config.fingerprint(sample_ids)

    arm_dir = Path(output_root) / config.experiment / config.arm
    arm_dir.mkdir(parents=True, exist_ok=True)
    meta_path = arm_dir / "run.json"
    predictions_path = arm_dir / "predictions.jsonl"
    diagnostics_path = arm_dir / "diagnostics.jsonl"
    grading_log = arm_dir / "grading.log"

    existing_meta = _load_json(meta_path) if meta_path.exists() else None
    if existing_meta and not force:
        if existing_meta.get("config_fingerprint") != fingerprint:
            raise AblationError(
                "配置/样本已变化，run.json 指纹不一致；使用 --force 重跑"
            )

    if not force:
        for record in _load_records(arm_dir).values():
            if record.get("config_fingerprint") != fingerprint:
                raise AblationError(
                    "配置/样本已变化，已有 record 指纹不一致；使用 --force 重跑"
                )

    started_at = (
        existing_meta.get("started_at")
        if existing_meta and not force and isinstance(existing_meta.get("started_at"), str)
        else _now()
    )
    meta: Dict[str, Any] = {
        "experiment": config.experiment,
        "arm": config.arm,
        "config": config.to_dict(),
        "config_fingerprint": fingerprint,
        "sample_ids": sample_ids,
        "sample_count": len(sample_ids),
        "run": config.to_dict()["run"],
        "model": DEFAULT_MODEL_NAME,
        "status": "running",
        "generation_status": "running",
        "grading_status": "pending",
        "started_at": started_at,
        "finished_at": None,
        "error": "",
        "grading_log": str(grading_log),
        "grading_report": None,
    }
    _write_json(meta_path, meta)

    generation_done = False
    grading: Optional[GradingResult] = None
    try:
        with _silence():
            records_by_id = _run_generation(
                config,
                selected,
                arm_dir,
                fingerprint,
                force=force,
            )
            records = [records_by_id[iid] for iid in sample_ids]
            _materialize(arm_dir, records, predictions_path, diagnostics_path)
            generation_done = True
            meta["generation_status"] = "ok"
            meta["status"] = "generated"
            _write_json(meta_path, meta)

            if skip_grading:
                meta["grading_status"] = "skipped"
            else:
                grading = run_grading(
                    config,
                    arm_dir,
                    predictions_path,
                    swebench_python=swebench_python,
                    force=force,
                    timeout=grading_timeout,
                    workers=config.run.workers,
                )
                meta["grading_status"] = grading.status
                meta["grading_report"] = (
                    str(grading.report_path) if grading.report_path else None
                )

            meta["status"] = "ok"
            meta["finished_at"] = _now()
            _write_json(meta_path, meta)
    except Exception as exc:
        meta["status"] = "error"
        meta["finished_at"] = _now()
        meta["error"] = f"{type(exc).__name__}: {exc}"
        if not generation_done:
            meta["generation_status"] = "error"
            meta["grading_status"] = "not_run"
        elif meta.get("grading_status") == "pending":
            meta["grading_status"] = "failed"
        _write_json(meta_path, meta)
        raise

    return RunResult(
        arm_dir=arm_dir,
        records=records,
        predictions_path=predictions_path,
        diagnostics_path=diagnostics_path,
        run_meta_path=meta_path,
        grading=grading,
    )


def _select_instances(
    config: AblationConfig,
    instances: Optional[Iterable[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    pool = list(instances) if instances is not None else load_instances(
        config.dataset, config.split
    )
    pool.sort(key=lambda item: item["instance_id"])
    selected = pool[: config.limit]
    if not selected:
        raise AblationError("没有可用实例")
    ids = [item["instance_id"] for item in selected]
    if len(set(ids)) != len(ids):
        raise AblationError("实例列表含重复 instance_id")
    return selected


def _run_generation(
    config: AblationConfig,
    instances: Sequence[Dict[str, Any]],
    arm_dir: Path,
    fingerprint: str,
    *,
    force: bool,
) -> Dict[str, Dict[str, Any]]:
    records = {} if force else _load_records(arm_dir)
    pending = [
        inst
        for inst in instances
        if force or not _is_complete(records.get(inst["instance_id"]))
    ]
    if not pending:
        return records

    def _run_one(instance: Dict[str, Any]) -> Dict[str, Any]:
        try:
            record = run_instance(
                instance,
                max_steps=config.run.max_steps,
                pull_timeout=config.run.pull_timeout,
                network=config.run.network,
                path_guard=config.security.path_guard,
                ablation=config,
            )
        except Exception as exc:  # noqa: BLE001 - 单实例失败不拖垮整臂
            record = _failed_record(instance["instance_id"], exc, config)
        record["config_fingerprint"] = fingerprint
        _write_json(_record_path(arm_dir, instance["instance_id"]), record)
        return record

    if config.run.workers <= 1:
        for instance in pending:
            records[instance["instance_id"]] = _run_one(instance)
        return records

    with ThreadPoolExecutor(max_workers=config.run.workers) as pool:
        futures = {pool.submit(_run_one, inst): inst["instance_id"] for inst in pending}
        for future in as_completed(futures):
            records[futures[future]] = future.result()
    return records


def _failed_record(
    instance_id: str,
    exc: Exception,
    config: AblationConfig,
) -> Dict[str, Any]:
    return {
        "instance_id": instance_id,
        "image": "",
        "model_name_or_path": DEFAULT_MODEL_NAME,
        "status": "error",
        "resolved": None,
        "model_patch": "",
        "patch_bytes": 0,
        "steps": 0,
        "tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "llm_requests": 0,
        "total_cost": 0.0,
        "duration_seconds": 0.0,
        "final_text": "",
        "error": f"{type(exc).__name__}: {exc}",
        "context_usage": empty_context_usage(),
        "diagnostics": {
            "path_guard": config.security.path_guard,
            "cache_hit_available": False,
            "context_flags": {
                "truncation": config.context.truncation,
                "summary": config.context.summary,
                "recall": config.context.recall,
            },
            "tools": list(config.tools),
            "path_guard_denials": 0,
        },
    }


def _materialize(
    arm_dir: Path,
    records: Sequence[Dict[str, Any]],
    predictions_path: Path,
    diagnostics_path: Path,
) -> None:
    predictions = [
        {
            "instance_id": record["instance_id"],
            "model_name_or_path": record.get("model_name_or_path") or DEFAULT_MODEL_NAME,
            "model_patch": record.get("model_patch", ""),
        }
        for record in records
    ]
    _write_jsonl(predictions_path, predictions)
    _write_jsonl(diagnostics_path, records)


def run_grading(
    config: AblationConfig,
    arm_dir: Path,
    predictions_path: Path,
    *,
    swebench_python: Optional[str] = None,
    force: bool = False,
    timeout: int = DEFAULT_GRADING_TIMEOUT,
    workers: Optional[int] = None,
) -> GradingResult:
    """调用官方 harness 判分；报告已存在时默认跳过。"""
    arm_dir = Path(arm_dir)
    report_dir = arm_dir / "grading"
    report_dir.mkdir(parents=True, exist_ok=True)
    run_id = _run_id(config)

    existing = _find_report(report_dir, run_id)
    if existing and not force:
        return GradingResult(status="skipped_existing", report_path=existing, command=[])

    python_prefix = _find_swebench_python(swebench_python)
    command = _grading_command(
        python_prefix,
        config.dataset,
        config.split,
        str(predictions_path),
        str(report_dir),
        run_id,
        workers or config.run.workers,
        timeout,
    )
    grading_log = arm_dir / "grading.log"
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    with open(grading_log, "w", encoding="utf-8") as log:
        proc = subprocess.run(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
    if proc.returncode != 0:
        raise AblationError(
            f"官方判分失败（exit {proc.returncode}），详见 {grading_log}"
        )

    report = _find_report(report_dir, run_id)
    if report is None:
        raise AblationError(f"官方判分结束但未找到报告: {report_dir}")
    return GradingResult(status="ok", report_path=report, command=command)


def _grading_command(
    python_prefix: Sequence[str],
    dataset: str,
    split: str,
    predictions: str,
    report_dir: str,
    run_id: str,
    workers: int,
    timeout: int,
) -> List[str]:
    return [
        *python_prefix,
        "-m",
        _SWEBENCH_MODULE,
        "-d",
        dataset,
        "-s",
        split,
        "-p",
        predictions,
        "-id",
        run_id,
        "--max_workers",
        str(workers),
        "-t",
        str(timeout),
        "--report_dir",
        report_dir,
    ]


def _find_swebench_python(explicit: Optional[str]) -> List[str]:
    """解析判分解释器：显式参数 > 环境变量 > 常见 conda 环境 > conda run。"""
    if explicit:
        return _python_prefix(explicit)

    from_env = os.getenv("SWEBENCH_PYTHON")
    if from_env:
        return _python_prefix(from_env)

    candidates = [
        Path.home() / "anaconda3" / "envs" / "swebench" / "bin" / "python",
        Path.home() / "miniconda3" / "envs" / "swebench" / "bin" / "python",
        Path("/opt/conda/envs/swebench/bin/python"),
        Path("/opt/miniconda3/envs/swebench/bin/python"),
    ]
    for candidate in candidates:
        if candidate.exists() and _can_import_swebench(str(candidate)):
            return [str(candidate)]

    conda = shutil.which("conda")
    if conda:
        prefix = [conda, "run", "--no-capture-output", "-n", "swebench", "python"]
        if _can_import_swebench(prefix):
            return prefix

    raise AblationError(
        "未找到可用的 swebench 解释器；请用 --swebench-python 指定，"
        "或设置 SWEBENCH_PYTHON 环境变量"
    )


def _python_prefix(value: str) -> List[str]:
    if value.startswith("conda:"):
        env_name = value.split(":", 1)[1] or "swebench"
        return ["conda", "run", "--no-capture-output", "-n", env_name, "python"]
    return [value]


def _can_import_swebench(python: str | Sequence[str]) -> bool:
    prefix = [python] if isinstance(python, str) else list(python)
    try:
        proc = subprocess.run(
            [*prefix, "-c", "import swebench"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _find_report(report_dir: Path, run_id: str) -> Optional[Path]:
    direct = report_dir / f"{run_id}.json"
    if direct.exists():
        return direct
    files = sorted(report_dir.glob("*.json"))
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and payload.get("run_id") == run_id:
            return path
    if len(files) == 1:
        return files[0]
    return None


def _run_id(config: AblationConfig) -> str:
    return f"{config.experiment}-{config.arm}"


def _record_path(arm_dir: Path, instance_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", instance_id).strip("._") or "instance"
    return arm_dir / "records" / f"{safe}.json"


def _load_records(arm_dir: Path) -> Dict[str, Dict[str, Any]]:
    records: Dict[str, Dict[str, Any]] = {}
    records_dir = arm_dir / "records"
    if not records_dir.exists():
        return records
    for path in sorted(records_dir.glob("*.json")):
        record = _load_json(path)
        instance_id = record.get("instance_id")
        if not isinstance(instance_id, str) or not instance_id:
            raise AblationError(f"record 缺少 instance_id: {path}")
        records[instance_id] = record
    return records


def _is_complete(record: Optional[Dict[str, Any]]) -> bool:
    """生成成功即完成；空补丁也是合法结果。"""
    return bool(record) and record.get("status") == "ok"


def _load_json(path: Path) -> Dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AblationError(f"无法读取 JSON {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise AblationError(f"JSON 根节点必须是对象: {path}")
    return payload


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _write_jsonl(path: Path, records: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    os.replace(tmp, path)


@contextlib.contextmanager
def _silence():
    """正常运行控制台零输出；错误由 run.json 记录。"""
    with open(os.devnull, "w", encoding="utf-8") as null:
        with contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
            yield


def _now() -> str:
    return datetime.now().astimezone().isoformat()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="运行一个 SWE-bench Lite 消融 arm。")
    parser.add_argument("--config", required=True, help="单臂 YAML 配置路径")
    parser.add_argument("--force", action="store_true", help="忽略续跑记录并重跑")
    parser.add_argument("--skip-grading", action="store_true", help="只生成，不判分")
    parser.add_argument("--swebench-python", default=None, help="官方 harness 解释器")
    args = parser.parse_args(argv)

    try:
        config = load_ablation_config(args.config)
    except AblationConfigError as exc:
        print(f"[ablation] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 启动期异常统一非零
        print(f"[ablation] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    try:
        run_ablation(
            config,
            force=args.force,
            skip_grading=args.skip_grading,
            swebench_python=args.swebench_python,
        )
    except AblationError as exc:
        # 正常路径静默；致命错误已写 run.json，再给终端一个可读原因。
        print(f"[ablation] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 运行期致命错误统一非零
        print(f"[ablation] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
