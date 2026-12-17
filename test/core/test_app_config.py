from pathlib import Path

import pytest
from pydantic import ValidationError

from agents.core.app_config import (
    ConfigError,
    api_key_from_env,
    load_config,
)


def _write(tmp_path: Path, text: str, name: str = "config.yaml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_partial_yaml_fills_defaults(tmp_path):
    path = _write(tmp_path, "llm:\n  model: my-model\n")

    config = load_config(path)

    assert config.llm.model == "my-model"
    assert config.llm.base_url == "https://api.deepseek.com"
    assert config.agent.max_steps == 25
    assert config.agent.max_run_tokens == 0
    assert config.context.window == 128000
    assert config.context.compression_threshold == 0.8
    assert config.context.truncation.enabled is False
    assert config.context.summary.enabled is False
    assert config.context.recall.enabled is False
    assert config.security.mode == "build"
    assert config.security.path_guard.enabled is True
    assert config.security.kernel_sandbox.enabled is True
    assert config.security.kernel_sandbox.backend == "auto"
    assert config.worker.task_timeout == 3600


def test_unknown_field_fails_fast(tmp_path):
    path = _write(tmp_path, "unknown_section: 1\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "unknown_section" in str(exc_info.value)


def test_type_error_fails_fast(tmp_path):
    path = _write(tmp_path, "llm:\n  temperature: hot\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "llm.temperature" in str(exc_info.value)


def test_out_of_range_fails_fast(tmp_path):
    path = _write(tmp_path, "context:\n  compression_threshold: 2.0\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "context.compression_threshold" in str(exc_info.value)


def test_invalid_truncation_combination_fails_fast(tmp_path):
    path = _write(
        tmp_path,
        "context:\n"
        "  truncation:\n"
        "    threshold: 100\n"
        "    head_chars: 80\n"
        "    tail_chars: 30\n",
    )

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "head_chars" in str(exc_info.value)


def test_invalid_yaml_root_fails_fast(tmp_path):
    path = _write(tmp_path, "- a\n- b\n")

    with pytest.raises(ConfigError):
        load_config(path)


def test_api_key_is_not_a_config_field(tmp_path):
    path = _write(tmp_path, "llm:\n  api_key: secret\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "api_key" in str(exc_info.value)


def test_api_key_comes_from_environment():
    assert api_key_from_env({"LLM_API_KEY": "from-env"}) == "from-env"

    with pytest.raises(ConfigError):
        api_key_from_env({})


def test_missing_config_fails_fast(tmp_path):
    path = tmp_path / "config.yaml"

    with pytest.raises(ConfigError, match="配置文件不存在"):
        load_config(path)

    assert not path.exists()


def test_config_is_frozen(tmp_path):
    path = _write(tmp_path, "agent:\n  max_steps: 7\n")
    config = load_config(path)

    with pytest.raises(ValidationError):
        config.agent.max_steps = 8


def test_tools_are_per_tool_blocks_with_defaults(tmp_path):
    path = _write(tmp_path, "tools:\n  Read:\n    enabled: false\n")

    config = load_config(path)

    assert config.tools.Read.enabled is False
    assert config.tools.Write.enabled is True
    assert config.tools.Bash.enabled is True


def test_unknown_tool_fails_fast(tmp_path):
    path = _write(tmp_path, "tools:\n  Recall:\n    enabled: true\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert "Recall" in str(exc_info.value)
