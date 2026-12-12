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

    config = load_config(path, role="web")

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
    assert config.web.port == 8000
    assert config.worker.task_timeout == 3600


def test_unknown_field_fails_fast(tmp_path):
    path = _write(tmp_path, "unknown_section: 1\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path, role="web")

    assert "unknown_section" in str(exc_info.value)


def test_type_error_fails_fast(tmp_path):
    path = _write(tmp_path, "llm:\n  temperature: hot\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path, role="web")

    assert "llm.temperature" in str(exc_info.value)


def test_out_of_range_fails_fast(tmp_path):
    path = _write(tmp_path, "context:\n  compression_threshold: 2.0\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path, role="web")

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
        load_config(path, role="web")

    assert "head_chars" in str(exc_info.value)


def test_invalid_yaml_root_fails_fast(tmp_path):
    path = _write(tmp_path, "- a\n- b\n")

    with pytest.raises(ConfigError):
        load_config(path, role="web")


def test_api_key_is_not_a_config_field(tmp_path):
    path = _write(tmp_path, "llm:\n  api_key: secret\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path, role="web")

    assert "api_key" in str(exc_info.value)


def test_api_key_comes_from_environment():
    assert api_key_from_env({"LLM_API_KEY": "from-env"}) == "from-env"

    with pytest.raises(ConfigError):
        api_key_from_env({})


def test_web_missing_config_is_generated(tmp_path):
    path = tmp_path / "config.yaml"

    config = load_config(path, role="web")

    assert path.exists()
    assert "#" in path.read_text(encoding="utf-8")
    assert config.agent.max_steps == 25
    assert config.tools.AskUser.enabled is True
    assert config.context.truncation.enabled is False
    assert "You are a coding assistant" in config.agent.prompt


def test_worker_missing_config_fails_fast(tmp_path):
    path = tmp_path / "config.yaml"

    with pytest.raises(ConfigError):
        load_config(path, role="worker")

    assert not path.exists()


def test_same_yaml_loads_for_web_and_worker(tmp_path):
    path = _write(tmp_path, "agent:\n  max_steps: 7\n")

    assert load_config(path, role="web") == load_config(path, role="worker")


def test_config_is_frozen(tmp_path):
    path = _write(tmp_path, "agent:\n  max_steps: 7\n")
    config = load_config(path, role="web")

    with pytest.raises(ValidationError):
        config.agent.max_steps = 8


def test_tools_are_per_tool_blocks_with_defaults(tmp_path):
    path = _write(tmp_path, "tools:\n  AskUser:\n    enabled: true\n")

    config = load_config(path, role="web")

    assert config.tools.AskUser.enabled is True
    assert config.tools.Read.enabled is True
    assert config.tools.Bash.enabled is True


def test_unknown_tool_fails_fast(tmp_path):
    path = _write(tmp_path, "tools:\n  Recall:\n    enabled: true\n")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path, role="web")

    assert "Recall" in str(exc_info.value)
