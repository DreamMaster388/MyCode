"""平台 agent 配置响应到统一 Config 的构造。"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from agents.core.app_config import Config, ConfigError, WorkerSettings

from .config import WorkerConfig

_TOOL_NAMES = ("Read", "Write", "Edit", "Bash", "Grep", "Glob")
_CONTEXT_SECTIONS = ("truncation", "summary", "recall")


def build_agent_config(
    response: dict[str, Any],
    expected_id: str,
    worker_config: WorkerConfig,
) -> Config:
    if not isinstance(response, dict):
        raise ConfigError("agent 配置响应必须是对象")
    if response.get("agent_config_id") != expected_id:
        raise ConfigError("agent 配置编号与任务不一致")
    raw = response.get("config")
    if not isinstance(raw, dict):
        raise ConfigError("agent 配置内容必须是对象")

    data = Config().model_dump()
    if "tools" in raw:
        data["tools"] = _tool_settings(raw["tools"])

    context = data["context"]
    for key in ("window", "compression_threshold"):
        if key in raw:
            context[key] = raw[key]
    for section in _CONTEXT_SECTIONS:
        if section not in raw:
            continue
        value = raw[section]
        if not isinstance(value, dict):
            raise ConfigError(f"agent 配置的 {section} 必须是对象")
        known = {key: value[key] for key in value if key in context[section]}
        context[section].update(known)

    data["worker"] = WorkerSettings(
        container=worker_config.container,
        task_timeout=worker_config.task_timeout,
    ).model_dump()
    try:
        return Config.model_validate(data, strict=True)
    except ValidationError as exc:
        messages = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            messages.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
        raise ConfigError("平台 agent 配置校验失败: " + "；".join(messages)) from exc


def _tool_settings(value: Any) -> dict[str, dict[str, bool]]:
    if not isinstance(value, list) or not value:
        raise ConfigError("agent 配置的 tools 必须是非空数组")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or item not in _TOOL_NAMES:
            raise ConfigError(f"agent 配置包含不支持的工具: {item}")
        names.append(item)
    if len(set(names)) != len(names):
        raise ConfigError("agent 配置的 tools 不能重复")
    selected = set(names)
    return {name: {"enabled": name in selected} for name in _TOOL_NAMES}


__all__ = ["build_agent_config"]
