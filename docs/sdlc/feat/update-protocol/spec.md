# Spec: worker 与 mock AgentLab 对齐当前平台协议

本规格取代 [AgentLab worker 队列与执行器](../agent-lab-worker/spec.md) 中队列协议、配置来源、mock AgentLab 与验收的约定；worker 无状态串行、生成/判分执行器的业务语义继续按该规格。worker 契约以 AgentLab 仓库的 `contracts/README.md` 与 `contracts/openapi.yaml` 为唯一真相源，本文不重抄字段表。

## 问题

AgentLab 已把 worker 协议推进到 attempt、租约重领与耗尽、统一结果体、按执行器校验结果、自动入队判分与 16/17 字段载荷，并新增按编号查询 agent 配置；MyCode worker 仍按旧协议发送请求，也没有消费平台配置。worker 连不上当前平台，mock 又会放过真实平台会拒绝的提交，两者都不能作为当前协议的验收依据。

## 方案

worker 按当前 AgentLab 协议领取、续租、提交任务，并从平台解析生成任务的 agent 配置；平台未提供的维度用 `Config` 默认值补齐。worker 不再加载本地 agent 配置，执行器把状态与结果体分开交给 worker。mock AgentLab 复刻 worker 可观察协议的状态机与校验，seed 同时提供任务与配置；真实验收随协议改造。

## 用户故事

1. 作为 worker 运维者，我想 worker 能直接连接当前 AgentLab 完成领取、续租与提交，以便任务不再因协议漂移被拒绝。
2. 作为实验人员，我想按任务从平台控制工具与上下文治理配置，以便调整配置不必改 worker 本地文件。
3. 作为平台维护者，我想旧执行在任务被重领后无法污染结果，以便重试不会混入过期提交。
4. 作为开发者，我想 mock 按真实平台的规则重领、耗尽和校验，以便联调时就能发现协议错误。
5. 作为评测者，我想保留一条真实单实例验收，以便确认新协议下生成、判分和默认配置仍能跑通。

## 实现决策

### worker 配置与配置解析

- worker 本地只保留 worker 配置：平台连接、`worker_id`、claim 等待时间、执行器开关、容器参数与任务超时。移除本地 agent 配置入口、加载函数、arms 样例和依赖它们的测试/文档；core 的 `Config` 与通用 YAML 加载能力保留。
- 生成任务在 claim 后由 runtime 按编号从平台现取配置，不缓存；判分任务不读配置。以 `Config()` 默认值为底，只覆盖平台能表达的工具与上下文治理字段。
- 平台未提供的字段取 `Config` 默认值，API key 仍只来自环境变量；`Config.trace.enabled` 默认关闭。worker 配置的容器与任务超时覆盖到每个任务的 `Config.worker`。
- 平台配置缺省字段用默认值；工具集存在时只启用列出的工具，空数组算非法，不能回退为默认六工具。`path_guard`、`kernel_sandbox` 与未知字段忽略；已知字段类型或取值非法、回复编号与任务不符都算配置无效。

### 协议与失败

- 任务信封中的 `attempt` 原样回传在心跳与提交里。提交顶层只含 `worker_id`、`attempt`、`status`、`result`；`result` 只放执行器字段，不再含 `status` 或 `agent_config_id`。worker 自己生成的失败结果仍须带任务载荷里的 `instance_id`。
- `claim` 的等待时间由 worker 配置的 `wait_seconds` 直接作为请求字段发出，替换 `claim_poll_timeout`；mock 按请求等待，不设固定服务端挂起时长。
- 执行器返回结构化的「状态 + 结果体」，worker 不再从扁平字典里拆状态。
- 配置获取的网络/5xx 错误退避重试；4xx、回复编号不符或配置无效时提交 `error` 结果后继续。心跳被 404/409/410 或不可重试错误终止后不再提交结果：配置尚未取到就放弃任务，已在执行则跑完当前执行但不提交，然后领下一条。
- `complete` 返回 410 丢弃本结果并继续；400/404/409/500 非零退出；503/网络错误按既有重试策略，耗尽后退出。

### mock AgentLab

- seed 文件改为单个对象：`agent_configs` 按编号保存配置内容，`tasks` 列出初始任务（`agent_config_id`、`executor`、`payload`）；不兼容旧的单任务/数组 seed。种子任务按 16/17 字段校验载荷，样例 fixture 去掉金标 `patch`。
- mock 复刻 worker 可观察协议：按请求 `wait_seconds` 挂起、`attempt` 递增、租约到期后可重领、三次耗尽、过期/归属判定顺序、已完成任务的重复提交幂等、结果与载荷校验；不做后台扫描器，过期在请求时惰性结算。校验失败按契约返回 400 与 `detail` 且不改任务状态，不用框架默认 422。
- 配置端点按平台契约包装 seed 中的配置内容原样返回，未知编号 404。生成 `ok` 自动入队判分任务：判分任务 `agent_config_id` 为 `null`，载荷为生成载荷十六字段加 `model_patch`；`complete` 响应始终带 `judge_task_id`。完成结果继续落盘供验收读取。

## 测试决策

默认设两个 seam：

- **worker 主循环**（假平台客户端与假执行器）：领取上报执行器与等待时间；配置以默认值为底只覆盖平台字段，同一编号的两次任务各取一次，判分不取配置；执行器返回的状态与结果体被分别发送；配置临时失败重试、无效配置回 error 后继续；心跳失效后不提交；410 丢弃继续，其它致命拒绝退出；自产错误结果保留 `instance_id`。
- **HTTP 契约**（真实客户端对 mock）：验证 wire 字段与 `attempt` 往返、`wait_seconds` 挂起与 204、重领与耗尽、判定顺序与幂等、结果校验失败不改状态、生成自动入队判分的 `null` 配置与十六字段加补丁、`judge_task_id` 恒出现、配置原样返回与 404、seed 载荷校验。

另设一个不进默认测试的真实验收：真实 SWE-bench 实例、容器与 LLM；seed 提供旧 `full` 臂中平台能表达的配置（六工具、truncation/summary/recall 开启），模型与提示词用默认值；断言生成补丁、至少一次心跳、判分 `resolved` 与报告/日志存在。

`Config` 默认关闭 trace、等待时间取值边界由现有配置单测补断言，不单设 seam。默认测试不跑真实 Docker/LLM；其余不测项见《不在范围》。

## 不在范围

- 修改 AgentLab 的协议、契约、后端或配置 schema，包括给平台配置增加模型、提示词等字段。
- 实现 `path_guard` / `kernel_sandbox` 的执行行为。
- 旧协议、旧 seed、旧本地 agent 配置或旧参数的兼容。
- mock 的管理端、数据集、数据库与并发调度。

## 补充说明

`wait_seconds` 缺省 30 秒，范围 0–60，0 表示短轮询。已知限制：平台配置不提供模型、`base_url`、提示词、步数等，且不保留环境变量或本地覆写，换这些设置只能改 `Config` 默认值。术语见 [GLOSSARY](../../../../GLOSSARY.md)，配置来源取舍见 [ADR 0024](../../../adr/0024-worker-agent-config-from-agentlab.md)。
