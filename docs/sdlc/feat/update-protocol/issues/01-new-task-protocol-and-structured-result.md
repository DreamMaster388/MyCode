# 01: 新任务协议与结构化结果

**要构建什么：** worker 与 mock 能按当前 AgentLab 任务协议完成一次普通往返，执行器返回状态与结果体两个独立部分；现有真实验收仍暂时使用本地 agent 配置。

**阻塞于：** 无（可立即开始）

**状态：** done

- [x] worker 的 claim 等待时间改由配置字段 `wait_seconds`（0–60）提供，并作为请求字段发送；mock 按每次请求的 `wait_seconds` 等待，空队列超时返回 204，不再有固定服务端挂起时长配置。
- [x] 任务信封带 `attempt`，心跳与提交请求都原样回传本次任务的 `attempt`；mock 在任务信封中返回该编号并保存在任务记录里。
- [x] 提交请求顶层只有 `worker_id`、`attempt`、`status`、`result`；执行器返回「状态 + 结果体」；`result` 不再包含 `status` 与 `agent_config_id`。
- [x] worker 自己产生的失败结果带有任务载荷中的 `instance_id`。
- [x] mock 的提交成功响应始终带 `judge_task_id` 键，无判分任务时为 `null`。
- [x] worker 主循环 seam 证明状态与结果体被分别提交且请求携带等待时间；HTTP 契约 seam 证明新字段往返、按请求等待与 204。
- [x] worker 配置样例、验收脚本与现有测试适配新的配置字段和结果结构，仍暂时使用本地 agent 配置。
