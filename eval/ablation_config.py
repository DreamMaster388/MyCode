"""单臂消融配置：加载、校验、指纹。

一个 YAML 只描述一个 arm。配置是纯数据，不依赖 Docker / LLM / 评测执行。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Sequence

import yaml

ALLOWED_TOOLS = ("Read", "Write", "Edit", "Bash", "Grep", "Glob")

_TOP_LEVEL_KEYS = {
    "experiment",
    "arm",
    "dataset",
    "split",
    "limit",
    "run",
    "context",
    "tools",
    "security",
}
_RUN_KEYS = {"max_steps", "workers", "network", "pull_timeout"}
_CONTEXT_KEYS = {"truncation", "summary", "recall"}
_SECURITY_KEYS = {"path_guard"}


class AblationConfigError(ValueError):
    """配置无法加载或校验失败。"""


@dataclass(frozen=True)
class RunSettings:
    max_steps: int = 50
    workers: int = 3
    network: str = "none"
    pull_timeout: int = 7200


@dataclass(frozen=True)
class ContextSettings:
    truncation: bool
    summary: bool
    recall: bool


@dataclass(frozen=True)
class SecuritySettings:
    path_guard: bool


@dataclass(frozen=True)
class AblationConfig:
    experiment: str
    arm: str
    dataset: str
    split: str
    limit: int
    run: RunSettings
    context: ContextSettings
    tools: tuple[str, ...]
    security: SecuritySettings

    def to_dict(self) -> Dict[str, Any]:
        """规范化配置快照，可直接写入 run 元数据。"""
        return {
            "experiment": self.experiment,
            "arm": self.arm,
            "dataset": self.dataset,
            "split": self.split,
            "limit": self.limit,
            "run": asdict(self.run),
            "context": asdict(self.context),
            "tools": list(self.tools),
            "security": asdict(self.security),
        }

    def fingerprint(self, sample_ids: Sequence[str]) -> str:
        """配置 + 有序样本的稳定指纹，供续跑判断是否同一实验。"""
        payload = {
            "config": self.to_dict(),
            "sample_ids": list(sample_ids),
        }
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_ablation_config(path: str | Path) -> AblationConfig:
    """读取并校验一个单臂 YAML。"""
    config_path = Path(path)
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AblationConfigError(f"无法读取配置文件 {config_path}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise AblationConfigError(f"YAML 解析失败: {exc}") from exc

    if not isinstance(raw, Mapping):
        raise AblationConfigError("配置根节点必须是映射（YAML object）")

    unknown = set(raw) - _TOP_LEVEL_KEYS
    if unknown:
        raise AblationConfigError(f"未知配置字段: {sorted(unknown)}")

    experiment = _safe_component(_required(raw, "experiment"), "experiment")
    arm = _safe_component(_required(raw, "arm"), "arm")
    dataset = _nonempty_str(_required(raw, "dataset"), "dataset")
    split = _nonempty_str(raw.get("split", "test"), "split")
    limit = _positive_int(_required(raw, "limit"), "limit")

    context_raw = _mapping(_required(raw, "context"), "context")
    _reject_unknown(context_raw, _CONTEXT_KEYS, "context")
    context = ContextSettings(
        truncation=_bool(_context_value(context_raw, "truncation"), "context.truncation"),
        summary=_bool(_context_value(context_raw, "summary"), "context.summary"),
        recall=_bool(_context_value(context_raw, "recall"), "context.recall"),
    )

    tools = _tools(_required(raw, "tools"))

    security_raw = _mapping(_required(raw, "security"), "security")
    _reject_unknown(security_raw, _SECURITY_KEYS, "security")
    if "path_guard" not in security_raw:
        raise AblationConfigError("缺少必填字段: security.path_guard")
    security = SecuritySettings(
        path_guard=_bool(security_raw["path_guard"], "security.path_guard")
    )

    run = _run_settings(raw.get("run", {}))

    return AblationConfig(
        experiment=experiment,
        arm=arm,
        dataset=dataset,
        split=split,
        limit=limit,
        run=run,
        context=context,
        tools=tools,
        security=security,
    )


def _required(raw: Mapping, key: str) -> Any:
    if key not in raw:
        raise AblationConfigError(f"缺少必填字段: {key}")
    return raw[key]


def _mapping(value: Any, name: str) -> Mapping:
    if not isinstance(value, Mapping):
        raise AblationConfigError(f"{name} 必须是映射")
    return value


def _reject_unknown(value: Mapping, allowed: set[str], name: str) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise AblationConfigError(f"{name} 含未知字段: {sorted(unknown)}")


def _nonempty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AblationConfigError(f"{name} 必须是非空字符串")
    return value


def _safe_component(value: Any, name: str) -> str:
    text = _nonempty_str(value, name)
    if text in (".", "..") or "/" in text or "\\" in text or "\x00" in text:
        raise AblationConfigError(f"{name} 必须是安全的路径分量: {text!r}")
    return text


def _positive_int(value: Any, name: str) -> int:
    if type(value) is not int or value <= 0:
        raise AblationConfigError(f"{name} 必须是正整数")
    return value


def _bool(value: Any, name: str) -> bool:
    if type(value) is not bool:
        raise AblationConfigError(f"{name} 必须是布尔值")
    return value


def _context_value(context: Mapping, key: str) -> Any:
    if key not in context:
        raise AblationConfigError(f"缺少必填字段: context.{key}")
    return context[key]


def _tools(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise AblationConfigError("tools 必须是非空列表")
    tools: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise AblationConfigError("tools 只能包含工具名")
        if item not in ALLOWED_TOOLS:
            raise AblationConfigError(f"未知工具: {item!r}")
        if item in tools:
            raise AblationConfigError(f"tools 含重复工具: {item!r}")
        tools.append(item)
    return tuple(tools)


def _run_settings(value: Any) -> RunSettings:
    raw = _mapping(value, "run")
    _reject_unknown(raw, _RUN_KEYS, "run")
    return RunSettings(
        max_steps=_positive_int(raw.get("max_steps", 50), "run.max_steps"),
        workers=_positive_int(raw.get("workers", 3), "run.workers"),
        network=_nonempty_str(raw.get("network", "none"), "run.network"),
        pull_timeout=_positive_int(raw.get("pull_timeout", 7200), "run.pull_timeout"),
    )


__all__ = [
    "ALLOWED_TOOLS",
    "AblationConfig",
    "AblationConfigError",
    "ContextSettings",
    "RunSettings",
    "SecuritySettings",
    "load_ablation_config",
]
