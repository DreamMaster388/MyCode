# 05: 自动串联与真实实例验收

**要构建什么：** mock 在生成成功后自动把同一实例与 model_patch 入队为判分任务；用一条真实 SWE-bench Lite 实例，一条命令跑通生成→判分，并检查补丁、心跳、官方报告与 resolved。README 与协议文档同步到新流程。

**阻塞于：** 03、04。

**状态：** ready-for-agent

- [ ] 生成任务 status=ok 后，mock 自动入队判分任务，携带同一 agent_config_id 与 model_patch；自动串联可关，关闭时只完成生成。
- [ ] 从 hf-mirror 取一条真实 SWE-bench Lite 实例作为 fixture；本地镜像与 swebench 环境可用。
- [ ] 一条命令完成 seed、启动 mock 与 worker，最终落盘生成与判分两条结果，不靠手工拼补丁。
- [ ] 验收检查生成补丁非空、至少一次心跳、判分结果带官方报告/日志、resolved 为布尔；resolved 真假都算通过。
- [ ] README 的评测与 worker 章节、协议文档按新流程更新，不再描述手工判分或本地批量。
- [ ] 真实端到端验收不进默认 pytest；默认单测在无 Docker、无 LLM 的环境下全绿。
