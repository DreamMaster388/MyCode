# 06: 自动官方判分

**要构建什么：** 生成完成后默认自动调用官方 harness 判分；数据集与切分来自配置，报告目录在 arm 输出下；`--skip-grading` 只生成，`--swebench-python` 覆盖自动发现；报告已存在时跳过，`--force` 重判；grading 日志与官方报告落盘；判分失败写元数据/日志并非零退出；正常路径控制台静默。

**阻塞于：** 01、05

**状态：** ready-for-agent

- [ ] 默认生成后自动判分；predictions 来自当前 arm；判分命令包含数据集、切分、predictions 与报告目录。
- [ ] `--skip-grading` 不调用 harness，元数据记录 skipped。
- [ ] 解释器优先 `--swebench-python`，否则自动发现 swebench conda 环境；找不到时失败并非零退出。
- [ ] 报告已存在时跳过；`--force` 重新判分，并与 05 的生成重跑一起覆盖。
- [ ] grading.log 与官方报告落盘；子进程输出不打印到控制台。
- [ ] 判分失败写元数据/日志并非零退出；不生成跨臂汇总。
- [ ] 测试用假判分进程断言命令、跳过、force 与失败路径；不真跑官方 harness；真实端到端手工 smoke。
