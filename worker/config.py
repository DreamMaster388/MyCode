"""worker 本地配置与 agent 配置的分层加载。"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agents.core.app_config import (
    Config,
    ConfigError,
    ContainerSettings,
    WorkerSettings,
    load_config,
)

DEFAULT_REPORT_DIR = "memory/worker/judge"


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


class _WorkerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PlatformSettings(_WorkerModel):
    base_url: str = Field(..., min_length=1)
    worker_id: str = Field(default_factory=default_worker_id, min_length=1)
    request_timeout: float = Field(40.0, gt=0)
    claim_poll_timeout: float = Field(30.0, ge=0)
    poll_interval: float = Field(1.0, gt=0)
    heartbeat_interval: float = Field(10.0, gt=0)


class GenerateExecutorSettings(_WorkerModel):
    enabled: bool = True


class JudgeExecutorSettings(_WorkerModel):
    enabled: bool = True
    swebench_python: str | None = None
    report_dir: str = Field(DEFAULT_REPORT_DIR, min_length=1)


class SafetyExecutorSettings(_WorkerModel):
    enabled: bool = False


class ExecutorsSettings(_WorkerModel):
    swebench_generate: GenerateExecutorSettings = Field(
        default_factory=GenerateExecutorSettings
    )
    swebench_judge: JudgeExecutorSettings = Field(
        default_factory=JudgeExecutorSettings
    )
    safety: SafetyExecutorSettings = Field(default_factory=SafetyExecutorSettings)


class WorkerConfig(_WorkerModel):
    platform: PlatformSettings
    executors: ExecutorsSettings = Field(default_factory=ExecutorsSettings)
    container: ContainerSettings = Field(default_factory=ContainerSettings)
    task_timeout: int = Field(3600, gt=0)

    @model_validator(mode="after")
    def _validate_executors(self) -> "WorkerConfig":
        if self.executors.safety.enabled:
            raise ValueError("safety 执行器尚未实现，不能启用")
        if not (
            self.executors.swebench_generate.enabled
            or self.executors.swebench_judge.enabled
        ):
            raise ValueError("至少启用一个执行器")
        return self


def load_worker_config(path: str | Path) -> WorkerConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigError(f"worker 配置不存在: {config_path}")
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取 worker 配置 {config_path}: {exc}") from exc
    try:
        raw: Any = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"worker 配置 YAML 解析失败: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("worker 配置根节点必须是映射（YAML object）")
    try:
        return WorkerConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from exc


def load_agent_config(path: str | Path) -> Config:
    config = load_config(path, role="worker")
    if config.trace.enabled:
        raise ConfigError("agent 配置必须关闭 trace")
    return config


def effective_agent_config(agent: Config, worker: WorkerConfig) -> Config:
    """把 worker 本地的容器参数与任务超时注入 agent 配置。"""
    return agent.model_copy(
        update={
            "worker": WorkerSettings(
                container=worker.container,
                task_timeout=worker.task_timeout,
            )
        }
    )


def _format_validation_error(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error["loc"])
        parts.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
    return "worker 配置校验失败: " + "; ".join(parts)


__all__ = [
    "DEFAULT_REPORT_DIR",
    "ExecutorsSettings",
    "GenerateExecutorSettings",
    "JudgeExecutorSettings",
    "PlatformSettings",
    "SafetyExecutorSettings",
    "WorkerConfig",
    "default_worker_id",
    "effective_agent_config",
    "load_agent_config",
    "load_worker_config",
]
