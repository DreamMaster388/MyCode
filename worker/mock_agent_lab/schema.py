"""mock AgentLab 的任务载荷形状校验。"""

from __future__ import annotations

import re
from typing import Any

_INSTANCE_ID = re.compile(r"^[A-Za-z0-9_.-]+__[A-Za-z0-9_.-]+-[0-9]+$")

_TEXT_FIELDS = (
    "image",
    "problem_statement",
    "eval_script",
    "repo",
    "version",
    "log_parser",
    "eval_type",
    "base_commit",
    "environment_setup_commit",
    "created_at",
)
_OPTIONAL_TEXT_FIELDS = ("test_patch", "difficulty", "hints_text")
_LIST_FIELDS = ("FAIL_TO_PASS", "PASS_TO_PASS")

_GENERATE_FIELDS = {
    "instance_id",
    "image",
    "problem_statement",
    "eval_script",
    "test_patch",
    "FAIL_TO_PASS",
    "PASS_TO_PASS",
    "repo",
    "version",
    "log_parser",
    "eval_type",
    "base_commit",
    "environment_setup_commit",
    "created_at",
    "difficulty",
    "hints_text",
}


def validate_task_payload(executor: str, payload: dict[str, Any]) -> None:
    if executor not in ("swebench_generate", "swebench_judge"):
        raise ValueError(f"不支持的执行器: {executor}")
    if not isinstance(payload, dict):
        raise ValueError("payload 必须是对象")

    fields = _GENERATE_FIELDS | ({"model_patch"} if executor == "swebench_judge" else set())
    keys = set(payload)
    missing = fields - keys
    extra = keys - fields
    if missing:
        raise ValueError(f"payload 缺少字段: {', '.join(sorted(missing))}")
    if extra:
        raise ValueError(f"payload 包含未知字段: {', '.join(sorted(extra))}")

    instance_id = payload["instance_id"]
    if not isinstance(instance_id, str) or not _INSTANCE_ID.fullmatch(instance_id):
        raise ValueError("payload.instance_id 格式不合法")
    for key in _TEXT_FIELDS:
        value = payload[key]
        if not isinstance(value, str) or not value:
            raise ValueError(f"payload.{key} 必须是非空字符串")
    for key in _OPTIONAL_TEXT_FIELDS:
        if not isinstance(payload[key], str):
            raise ValueError(f"payload.{key} 必须是字符串")
    for key in _LIST_FIELDS:
        value = payload[key]
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item for item in value
        ):
            raise ValueError(f"payload.{key} 必须是非空字符串数组")
    if executor == "swebench_judge" and not isinstance(payload["model_patch"], str):
        raise ValueError("payload.model_patch 必须是字符串")


__all__ = ["validate_task_payload"]
