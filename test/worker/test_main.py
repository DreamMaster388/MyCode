"""worker 启动入口的配置失败路径。"""

from __future__ import annotations

from worker.main import main


def test_missing_config_exits_nonzero(tmp_path):
    code = main(["--config", str(tmp_path / "missing-worker.yaml")])

    assert code == 2
