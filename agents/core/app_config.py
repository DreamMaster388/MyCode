"""统一配置模型与 YAML 加载。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Mapping, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .defaults import DEFAULT_SYSTEM_PROMPT


class ConfigError(ValueError):
    """配置无法加载或校验失败。"""


class _ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RetrySettings(_ConfigModel):
    max_retries: int = Field(3, ge=0)
    base_delay: float = Field(1.0, ge=0)
    max_delay: float = Field(60.0, ge=0)
    backoff_factor: float = Field(2.0, ge=1.0)
    jitter: bool = True


class LLMSettings(_ConfigModel):
    model: str = Field("deepseek-chat", min_length=1)
    base_url: str = Field("https://api.deepseek.com", min_length=1)
    temperature: float = Field(0.7, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(None, gt=0)
    timeout: int = Field(60, gt=0)
    retry: RetrySettings = Field(default_factory=RetrySettings)


class AgentSettings(_ConfigModel):
    max_steps: int = Field(25, gt=0)
    max_run_tokens: int = Field(0, ge=0)
    prompt: str = DEFAULT_SYSTEM_PROMPT


class ToolSettings(_ConfigModel):
    enabled: bool = True


class ToolsSettings(_ConfigModel):
    Read: ToolSettings = Field(default_factory=ToolSettings)
    Write: ToolSettings = Field(default_factory=ToolSettings)
    Edit: ToolSettings = Field(default_factory=ToolSettings)
    Bash: ToolSettings = Field(default_factory=ToolSettings)
    Grep: ToolSettings = Field(default_factory=ToolSettings)
    Glob: ToolSettings = Field(default_factory=ToolSettings)


class TruncationSettings(_ConfigModel):
    enabled: bool = False
    threshold: int = Field(2000, gt=0)
    head_chars: int = Field(1500, ge=0)
    tail_chars: int = Field(500, ge=0)

    @model_validator(mode="after")
    def _validate_budget(self) -> "TruncationSettings":
        if self.head_chars + self.tail_chars > self.threshold:
            raise ValueError("head_chars + tail_chars 不能大于 threshold")
        return self


class SummarySettings(_ConfigModel):
    enabled: bool = False
    keep_rounds: int = Field(10, ge=1)


class RecallSettings(_ConfigModel):
    enabled: bool = False


class PathGuardSettings(_ConfigModel):
    enabled: bool = True


class KernelSandboxSettings(_ConfigModel):
    enabled: bool = True
    backend: Literal["auto", "landlock", "bwrap"] = "auto"


class SecuritySettings(_ConfigModel):
    mode: Literal["plan", "build", "trusted"] = "build"
    path_guard: PathGuardSettings = Field(default_factory=PathGuardSettings)
    kernel_sandbox: KernelSandboxSettings = Field(
        default_factory=KernelSandboxSettings
    )


class ContextSettings(_ConfigModel):
    window: int = Field(128000, gt=0)
    compression_threshold: float = Field(0.8, gt=0.0, le=1.0)
    truncation: TruncationSettings = Field(default_factory=TruncationSettings)
    summary: SummarySettings = Field(default_factory=SummarySettings)
    recall: RecallSettings = Field(default_factory=RecallSettings)


class TraceSettings(_ConfigModel):
    enabled: bool = True
    dir: str = Field("memory/traces", min_length=1)
    sanitize: bool = True
    html_include_raw_response: bool = False


class ContainerSettings(_ConfigModel):
    network: str = Field("none", min_length=1)
    pull_timeout: int = Field(7200, gt=0)
    workdir: str = Field("/testbed", min_length=1)


class WorkerSettings(_ConfigModel):
    container: ContainerSettings = Field(default_factory=ContainerSettings)
    task_timeout: int = Field(3600, gt=0)


class Config(_ConfigModel):
    llm: LLMSettings = Field(default_factory=LLMSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    tools: ToolsSettings = Field(default_factory=ToolsSettings)
    context: ContextSettings = Field(default_factory=ContextSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    trace: TraceSettings = Field(default_factory=TraceSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)


def load_config(path: str | Path) -> Config:
    """加载一份已存在的 YAML 配置。"""
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigError(f"配置文件不存在: {config_path}")

    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {config_path}: {exc}") from exc

    try:
        raw = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 解析失败: {exc}") from exc

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("配置根节点必须是映射（YAML object）")

    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc)) from exc


def api_key_from_env(env: Optional[Mapping[str, str]] = None) -> str:
    """从环境变量读取 LLM API key；缺失时 fail-fast。"""
    source = os.environ if env is None else env
    value = source.get("LLM_API_KEY")
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("缺少环境变量 LLM_API_KEY")
    return value.strip()


def _format_validation_error(exc: ValidationError) -> str:
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        messages.append(f"{location}: {error['msg']}")
    return "；".join(messages)


__all__ = [
    "Config",
    "ConfigError",
    "api_key_from_env",
    "load_config",
]
