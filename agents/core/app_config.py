"""统一配置模型与 YAML 加载。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Mapping, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .defaults import DEFAULT_SYSTEM_PROMPT

DEFAULT_CONFIG_TEMPLATE = """\
# MyCode 配置。敏感项（如 LLM API key）只从环境变量读取，不要写在这里。
llm:
  # api_key 从 LLM_API_KEY 环境变量读取
  model: deepseek-chat
  base_url: https://api.deepseek.com
  temperature: 0.7
  max_tokens: null
  timeout: 60
  retry:
    max_retries: 3
    base_delay: 1.0
    max_delay: 60.0
    backoff_factor: 2.0
    jitter: true

agent:
  max_steps: 25
  max_run_tokens: 0
  # 完整 system prompt
  prompt: |
    __DEFAULT_PROMPT__

tools:
  Read: {enabled: true}
  Write: {enabled: true}
  Edit: {enabled: true}
  Bash: {enabled: true}
  Grep: {enabled: true}
  Glob: {enabled: true}
  AskUser: {enabled: true}

context:
  window: 128000
  compression_threshold: 0.8
  truncation: {enabled: false, threshold: 2000, head_chars: 1500, tail_chars: 500}
  summary: {enabled: false, keep_rounds: 10}
  recall: {enabled: false}

security:
  mode: build
  path_guard: {enabled: true}
  kernel_sandbox: {enabled: true, backend: auto}

trace:
  enabled: true
  dir: memory/traces
  sanitize: true
  html_include_raw_response: false

web:
  host: 127.0.0.1
  port: 8000

worker:
  container: {network: none, pull_timeout: 7200, workdir: /testbed}
  task_timeout: 3600
"""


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
    AskUser: ToolSettings = Field(
        default_factory=lambda: ToolSettings(enabled=False)
    )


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


class ContextSettings(_ConfigModel):
    window: int = Field(128000, gt=0)
    compression_threshold: float = Field(0.8, gt=0.0, le=1.0)
    truncation: TruncationSettings = Field(default_factory=TruncationSettings)
    summary: SummarySettings = Field(default_factory=SummarySettings)
    recall: RecallSettings = Field(default_factory=RecallSettings)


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


class TraceSettings(_ConfigModel):
    enabled: bool = True
    dir: str = Field("memory/traces", min_length=1)
    sanitize: bool = True
    html_include_raw_response: bool = False


class WebSettings(_ConfigModel):
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)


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
    web: WebSettings = Field(default_factory=WebSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)


def load_config(
    path: str | Path,
    *,
    role: Literal["web", "worker"],
) -> Config:
    """加载一份 YAML；Web 缺失时生成默认文件，worker 缺失时报错。"""
    if role not in ("web", "worker"):
        raise ConfigError(f"未知入口: {role!r}")

    config_path = Path(path)
    if not config_path.exists():
        if role == "web":
            write_default_config(config_path)
        else:
            raise ConfigError(f"worker 配置不存在: {config_path}")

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


def write_default_config(path: str | Path) -> None:
    """写入带注释的默认配置；文件已存在时不覆盖。"""
    config_path = Path(path)
    if config_path.exists():
        return
    config_path.parent.mkdir(parents=True, exist_ok=True)
    prompt = "\n".join(
        "    " + line if line else ""
        for line in DEFAULT_SYSTEM_PROMPT.splitlines()
    )
    text = DEFAULT_CONFIG_TEMPLATE.replace("    __DEFAULT_PROMPT__", prompt)
    config_path.write_text(text, encoding="utf-8")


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
    "write_default_config",
]
