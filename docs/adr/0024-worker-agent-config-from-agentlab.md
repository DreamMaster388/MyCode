# 0024 worker 按任务从 AgentLab 解析 agent 配置

- 状态：已接受（2026-12-23）

worker 不再接收 `--agent-config`，也不再加载本地 agent YAML：生成任务 `claim` 后由 runtime 按 `agent_config_id` 从 `GET /api/agent-configs/{id}` 现取配置（不缓存），以 `Config()` 默认值为底，只覆盖平台能表达的工具与上下文治理字段；模型、`base_url`、提示词、`max_steps` 等平台不提供的维度固定使用 `Config` 默认值，API key 仍只读环境变量，`Config.trace.enabled` 默认改为关闭。`path_guard`、`kernel_sandbox` 与未知字段宽松忽略，已知字段类型或取值非法则任务回 `complete(error)`；判分任务不读配置。取舍是用失去本地按部署或消融臂定制模型与提示词的灵活性，换平台统一配置和 worker 更少的配置入口；代价是平台配置只覆盖部分行为，未覆盖字段只能改代码默认值，真实评测无法再通过本地 YAML 切换模型或提示词。这个决定难以回退：本地 `--agent-config`、arms 与 worker 加载函数一旦删除，执行链路就没有注入模型、提示词或统一下发其它维度的入口，恢复需重建本地配置加载与执行器传参。它取代 ADR 0011 中「worker 本地加载一份 agent 配置、`agent_config_id` 只回显、后续替换为配置库查询」的过渡约定；worker 本地保留 worker 配置、无状态与单任务串行继续有效。
