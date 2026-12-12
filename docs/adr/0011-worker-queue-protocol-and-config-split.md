# 0011 worker 队列协议与配置拆分

- 状态：已接受（2026-12-12）

worker 通过 AgentLab 的 3 个 HTTP 端点（claim / heartbeat / complete）拉取任务：claim 长轮询并上报支持的执行器类型，心跳只续租，complete 回传生成或判分结果；`worker/mock_agent_lab` 是仅覆盖 worker 侧测试与单实例验收的协议参考实现。worker 本地配置（平台连接、执行器、容器、任务超时）与 agent 配置（模型、提示词、工具、上下文）分离：任务只带 `agent_config_id`，本轮 worker 本地加载一份 agent 配置并回显编号，后续替换为 AgentLab 配置库查询。

用「配置拆分 + 任务只带编号」换平台侧统一管理 agent 配置、worker 保持本地可启动；代价是 worker 启动需要两份配置，且 `agent_config_id` 在本轮不真正解析。ADR 0009 的「一个 worker 进程固定一份统一配置」被本决策取代，其余 worker 无状态、单任务串行、平台负责编排的结论继续有效。
