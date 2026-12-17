"""行为基线场景：基线自有的稳定输入格式。"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

TOOL_NAMES = ("Read", "Write", "Edit", "Bash", "Grep", "Glob")
ToolName = Literal["Read", "Write", "Edit", "Bash", "Grep", "Glob"]


class ScenarioError(ValueError):
    """场景文件无法加载或不符合格式。"""


class _ScenarioModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResponseToolCall(_ScenarioModel):
    id: str
    name: str
    # 模型给出的原始 JSON 文本，原样进入后续请求历史。
    arguments: str


class ModelResponse(_ScenarioModel):
    content: str = ""
    reasoning: Optional[str] = None
    tool_calls: list[ResponseToolCall] = Field(default_factory=list)
    usage: Optional[dict[str, Any]] = None


class AgentSection(_ScenarioModel):
    max_steps: int = Field(25, gt=0)
    max_run_tokens: int = Field(0, ge=0)
    # 省略时使用被测实现当前的默认系统提示词。
    prompt: Optional[str] = None


class LLMSection(_ScenarioModel):
    model: str = "baseline-model"
    temperature: float = Field(0.0, ge=0.0, le=2.0)
    max_tokens: Optional[int] = Field(None, gt=0)
    responses: list[ModelResponse] = Field(min_length=1)


class TruncationSection(_ScenarioModel):
    enabled: bool = False
    threshold: int = Field(2000, gt=0)
    head_chars: int = Field(1500, ge=0)
    tail_chars: int = Field(500, ge=0)

    @model_validator(mode="after")
    def _check_budget(self) -> "TruncationSection":
        if self.head_chars + self.tail_chars > self.threshold:
            raise ValueError("head_chars + tail_chars 不能大于 threshold")
        return self


class SummarySection(_ScenarioModel):
    enabled: bool = False
    keep_rounds: int = Field(10, ge=1)


class RecallSection(_ScenarioModel):
    enabled: bool = False


class ContextSection(_ScenarioModel):
    window: int = Field(128000, gt=0)
    compression_threshold: float = Field(0.8, gt=0.0, le=1.0)
    truncation: TruncationSection = Field(default_factory=TruncationSection)
    summary: SummarySection = Field(default_factory=SummarySection)
    recall: RecallSection = Field(default_factory=RecallSection)


class SecuritySection(_ScenarioModel):
    mode: Literal["plan", "build", "trusted"] = "build"
    path_guard: bool = True
    read_grants: list[str] = Field(default_factory=list)
    write_grants: list[str] = Field(default_factory=list)
    approvals: list[Literal["allow", "deny"]] = Field(default_factory=list)


class Scenario(_ScenarioModel):
    task: str
    files: dict[str, str] = Field(default_factory=dict)
    links: dict[str, str] = Field(default_factory=dict)
    agent: AgentSection = Field(default_factory=AgentSection)
    llm: LLMSection
    tools: list[ToolName] = Field(default_factory=lambda: list(TOOL_NAMES))
    context: ContextSection = Field(default_factory=ContextSection)
    security: SecuritySection = Field(default_factory=SecuritySection)

    @field_validator("tools")
    @classmethod
    def _unique_tools(cls, value: list[ToolName]) -> list[ToolName]:
        if len(set(value)) != len(value):
            raise ValueError("tools 不允许重复")
        return value

    @model_validator(mode="after")
    def _check_paths(self) -> "Scenario":
        for path in self.files:
            _relative_path(path, what=f"files[{path!r}]")
        for path, target in self.links.items():
            _relative_path(path, what=f"links 路径 {path!r}")
            _relative_path(target, what=f"links[{path!r}] 目标")
            if path in self.files:
                raise ValueError(f"路径同时出现在 files 与 links 中: {path}")
        for path in (*self.security.read_grants, *self.security.write_grants):
            _relative_path(path, what="security grant", allow_dot=True)
        return self


def _relative_path(value: str, *, what: str, allow_dot: bool = False) -> None:
    """场景里的路径一律相对场景根目录，且不得逃出根目录。"""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what}: 路径不能为空")
    if "\\" in value:
        raise ValueError(f"{what}: 路径必须使用 / 分隔")
    path = PurePosixPath(value)
    if path.is_absolute():
        raise ValueError(f"{what}: 路径必须是相对路径")
    if ".." in path.parts:
        raise ValueError(f"{what}: 路径不得包含 ..")
    if str(path) == "." and not allow_dot:
        raise ValueError(f"{what}: 路径不能指向场景根目录")


def load_scenario(path: str | Path) -> Scenario:
    scenario_path = Path(path)
    if not scenario_path.exists():
        raise ScenarioError(f"场景文件不存在: {scenario_path}")
    try:
        raw = yaml.safe_load(scenario_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ScenarioError(f"无法读取场景文件 {scenario_path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ScenarioError(f"场景 YAML 解析失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScenarioError("场景根节点必须是映射（YAML object）")
    try:
        return Scenario.model_validate(raw)
    except ValidationError as exc:
        raise ScenarioError(_format_validation_error(exc)) from exc


def _format_validation_error(exc: ValidationError) -> str:
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        messages.append(f"{location}: {error['msg']}")
    return "；".join(messages)


__all__ = [
    "AgentSection",
    "ContextSection",
    "LLMSection",
    "ModelResponse",
    "ResponseToolCall",
    "Scenario",
    "ScenarioError",
    "SecuritySection",
    "TOOL_NAMES",
    "load_scenario",
]

