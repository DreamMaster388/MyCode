"""SWE-bench 实例字段适配：只保留 worker 需要的激活命令提取。"""

from __future__ import annotations

import re


def eval_activation_prefix(instance: dict) -> str:
    """从 eval_script 提取激活仓库 conda 环境的前缀命令。

    典型 eval_script 开头：
        #!/bin/bash
        set -uxo pipefail
        source /opt/miniconda3/bin/activate
        conda activate testbed
        cd /testbed
    返回可直接拼在命令前的 "source ... && conda activate ... && cd /testbed"。
    """
    script = instance.get("eval_script") or ""
    source_line = None
    conda_line = None
    for line in script.splitlines():
        stripped = line.strip()
        if source_line is None and re.match(r"(source|\.)\s+\S*activate", stripped):
            source_line = stripped
        if conda_line is None and re.match(r"conda\s+activate\s+\S+", stripped):
            conda_line = stripped
        if source_line and conda_line:
            break

    parts = []
    if source_line:
        parts.append(source_line)
    if conda_line:
        parts.append(conda_line)
    parts.append("cd /testbed")
    return " && ".join(parts)


__all__ = ["eval_activation_prefix"]
