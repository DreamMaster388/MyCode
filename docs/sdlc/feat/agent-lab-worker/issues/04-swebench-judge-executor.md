# 04: swebench 判分执行器

**要构建什么：** 领取判分任务后，worker 用任务里的完整实例与 model_patch 调官方 SWE-bench harness 判分，返回 resolved、FAIL_TO_PASS / PASS_TO_PASS 摘要以及日志、报告路径；空补丁与 harness 失败各有明确结果。

**阻塞于：** 02。

**状态：** ready-for-agent

- [ ] 判分执行器把完整实例与 model_patch 写成本地单实例数据集和 predictions，调用官方 harness；不依赖 HF 直连或外部数据集。
- [ ] harness 正常跑完时返回 status=ok、resolved 与 FAIL_TO_PASS / PASS_TO_PASS 摘要，并保留日志与报告路径。
- [ ] harness 自身异常或超时返回 status=error，不把基建失败报成 resolved=false。
- [ ] 空补丁返回 status=ok、resolved=false、reason=empty_patch，不启动 harness。
- [ ] 解释器按 worker 配置、SWEBENCH_PYTHON、swebench conda 环境的顺序解析；找不到时启动期 fail-fast。
- [ ] 用假 harness 测试命令构造、结果解析、空补丁与失败路径；真实 harness 的端到端留给 05。
