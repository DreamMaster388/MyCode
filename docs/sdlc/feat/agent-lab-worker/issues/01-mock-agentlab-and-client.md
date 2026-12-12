# 01: 协议客户端与 mock AgentLab

**要构建什么：** worker 侧能用 3 个 HTTP 端点与 mock AgentLab 完成一次真实交互：领取任务、按租约续租、提交成功或失败结果。mock 有内存任务表、可配置租约与 seed 工具，客户端能把空队列、过期与网络错误区分开。

**阻塞于：** 无（可立即开始）。

**状态：** ready-for-agent

- [ ] mock 只暴露 claim / heartbeat / complete 三个端点；claim 长轮询超时可配置，空队列返回 204，有任务时返回 task_id、agent_config_id、executor 与 payload。
- [ ] claim 请求携带 worker_id 与 executors，mock 只把任务分配给能力匹配的 worker；同一任务在租约内不会被重复领取。
- [ ] heartbeat 只续租，不改变任务状态；租约内成功，租约过期后 heartbeat 与 complete 返回 410，未知任务返回 404。
- [ ] complete 接收 status（ok/error）与 result，成功后将结果落盘到可配置目录；同一任务重复提交不覆盖已记录结果。
- [ ] 客户端封装三个请求，把 204 与失败区分开；遇到网络错误、5xx、404、410 时返回可判别的结果，不把空队列当异常。
- [ ] seed 工具能投放一个任务并指定 agent_config_id、executor 与 payload；测试不依赖 Docker、LLM 或真实平台。
- [ ] 用真实客户端对 mock app 的测试覆盖正常领取/续租/提交、空队列、能力不匹配、租约过期与重复提交。
