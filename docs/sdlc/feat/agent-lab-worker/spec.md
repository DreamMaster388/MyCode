# Spec: AgentLab worker 队列与执行器

## 问题
当前仓库只有单实例生成函数，worker 没有启动入口、队列客户端、心跳和判分能力；平台无法把任务分给 worker，判分仍要本地手工调用官方 harness。实验平台上线后，MyCode 需要作为无状态 worker 领取生成/判分任务并回传结果。

## 方案
新增 worker 进程：启动时加载本地 worker 配置与一份 agent 配置，向 AgentLab 长轮询 claim；按任务类型交给生成或判分执行器执行，期间定时心跳续租，结束后 complete 回传结果。提供仅覆盖 worker 侧测试与单实例验收的 mock AgentLab，支持一条真实 SWE-bench Lite 实例从生成到官方判分的完整链路。

## 用户故事
1. 作为平台侧，我想让 worker 启动后自动领取任务并上报能力，以便按执行器类型分发。
2. 作为评测者，我想让同一个 worker 既能生成补丁又能判分，以便一条链路跑完单个实例。
3. 作为评测者，我想看到任务执行期间持续续租、完成后结果落盘，以便判断 worker 是否真的在跑。
4. 作为开发者，我想用 mock 平台和假执行器测试领取、心跳、完成与失败路径，以便不依赖 Docker 和 LLM。
5. 作为维护者，我想让 worker 配置与 agent 配置分开，以便后续接入 AgentLab 配置库而不改执行逻辑。

## 实现决策

### 配置与启动
- worker 配置由 `worker/config.py` 的 `WorkerConfig` 承载：`platform`（base_url、worker_id、claim 长轮询、心跳间隔、请求超时）、`executors`（启用的执行器、judge 解释器与报告目录）、`container`、`task_timeout`；启动用 `--config` 显式指定。
- agent 配置复用统一 `Config`，启动用 `--agent-config` 本地加载；runtime 用 worker 的 `container`/`task_timeout` 覆盖 `Config.worker`；`configs/arms/*.yaml` 不再写 `worker` 段。
- 任务只带 `agent_config_id`，不内联 agent 配置；本轮 worker 不查库，保留 `load_agent_config(id)` 接缝，后续替换为 AgentLab 配置库查询。
- 配置加载失败（未知字段、非法值、缺少必填、agent trace 开启）在启动期 fail-fast；`worker_id` 缺省 `hostname-pid`。
- 进程内串行；SIGINT 停止领取新任务，跑完当前任务退出。

### 协议（mock 即参考实现）
- claim：`POST /api/tasks/claim`，请求带 `worker_id` 与 `executors`；服务端最多挂起 30s，有任务返回 `task_id`、`agent_config_id`、`executor`、`payload`，空返回 204 后继续 claim。
- heartbeat：`POST /api/tasks/{id}/heartbeat`，请求带 `worker_id`；只续租，成功返回剩余租约；404/410 表示任务不存在或租约失效。
- complete：`POST /api/tasks/{id}/complete`，请求带 `worker_id`、`status`（`ok`/`error`）与 `result`；成功返回 `accepted`；410 表示租约已失效。
- 生成任务 `payload` 是完整 SWE-bench 实例；判分任务 `payload` 是完整实例加 `model_patch`。
- 生成结果含 `agent_config_id`、补丁、状态/错误、步数与 token/usage、诊断与上下文用量；判分结果含 `agent_config_id`、`resolved`、`FAIL_TO_PASS` / `PASS_TO_PASS` 摘要与日志、报告路径。
- 心跳不携带进度；收到 410 只停止续租并记日志，不中断正在执行的任务。
- 任务失败也 complete(error)；complete 遇到网络错误/5xx 最多尝试 3 次（指数退避），仍失败则非零退出；4xx 不重试，记日志后非零退出；不落本地队列、不做补发。
- claim 与 heartbeat 遇到网络错误/5xx 按轮询或心跳间隔重试，不退出；claim 4xx 视为协议或配置错误，非零退出。
- 本轮不做认证与 TLS；mock 与 worker 都按无鉴权实现。

### 执行器
- 执行器接口在 `worker/executors/base.py`，注册表在 `worker/register.py`；按配置启用的类型构造，claim 时上报类型列表；`safety` 只留占位类，不注册、默认不启用。
- `swebench_generate` 薄适配 `eval.container_runner.run_task`：不复制生成逻辑，不改 eval 包；结果补上 `agent_config_id`。
- `swebench_judge` 把任务实例写成本地单实例 JSON 与 predictions，子进程调用官方 `swebench.harness.run_evaluation`；解释器按 worker 配置、`SWEBENCH_PYTHON`、`swebench` conda 环境的顺序解析，找不到 fail-fast；harness 输出、报告与实例日志保留到报告目录。
- 判分语义：harness 正常跑完返回 `status=ok` 与 `resolved` 真假；harness 自身异常/超时返回 `status=error`；空补丁直接返回 `status=ok`、`resolved=false`、`reason=empty_patch`，不启动 harness。
- 生成与判分共用 `task_timeout` 兜底；超时按 error 结果 complete。

### mock AgentLab
- `worker/mock_agent_lab` 用 FastAPI + 内存任务表实现 3 个端点与租约；任务从 fixture 或 CLI seed；生成成功（`status=ok`）后自动把同一实例与 `model_patch` 入队为判分任务（可关）。
- 租约到期标记 expired，迟到的心跳/complete 返回 410，不重新入队；结果与日志落盘到可配置目录，供验收检查。
- mock 不做数据集、并发调度与指标汇总；`agent_config_id` 用 fixture 里的固定值。

### 取舍
- 用两份配置 + 任务只带编号，换平台统一管理 agent 配置与 worker 本地可启动；代价是本轮编号不解析。
- 把判分拆成独立执行器，换生成与判分可分别重跑；代价是一条实例链路要两次 claim。

## 测试决策
Seam 1：`WorkerRuntime` 主循环，注入假平台客户端与假执行器。断言 claim 上报启用的执行器、进程内串行、执行期间只续租、成功后 complete、失败也 complete(error)、complete 的网络/5xx 最多尝试 3 次后停止、complete 的 4xx 不重试、claim/heartbeat 网络错误不退出、SIGINT 不再 claim。

Seam 2：mock HTTP app + 真实 `worker.client`，用 TestClient。断言 worker 能按契约领取、续租、提交并被 mock 接受；空队列不误判为错误；租约过期后迟到的请求被拒绝；`agent_config_id` 原样透传；生成成功后能领到判分任务；结果落盘可查。

Seam 3：执行器与配置装配，用假 `run_task`、假 harness 子进程与临时目录。断言 generate 透传任务并补编号、judge 生成正确的单实例 JSON/命令并解析 resolved、空补丁与 harness 失败走不同状态、safety 未注册、worker/agent 配置分离与覆盖生效、非法配置启动期拒绝。

Seam 4：真实一条链路验收（不进默认 pytest）：真实 SWE-bench Lite 实例、真实 LLM、本地镜像、官方 harness。断言生成补丁非空、至少一次心跳、judge 有官方报告/日志、最终 `resolved` 为布尔；`resolved` 真假都算通过。

不测：真实 Docker/LLM/harness 在默认单测中的成功性；多 worker 并发；AgentLab 配置库、认证与 TLS；浏览器界面。

## 不在范围
- AgentLab 配置库查询与 `agent_config_id` 的真实解析。
- 多任务并发、任务取消、断点续跑与本地结果补发。
- 数据集加载、跨实例汇总、指标统计与实验编排。
- 真实 AgentLab 的鉴权、TLS 与错误码兼容。

## 补充说明
- 默认值：心跳 10s、租约 60s、claim 长轮询 30s、`task_timeout=3600`。
- 已知限制：生成任务执行超过租约且心跳失败时，平台可能已判定过期，worker 仍会跑完并尝试 complete。
- 已知限制：本轮 agent 配置固定为启动时加载的一份，不同 `agent_config_id` 的任务实际使用同一份配置。
- 术语见 [GLOSSARY.md](../../../../GLOSSARY.md)，架构决策见 [ADR 0011](../../../adr/0011-worker-queue-protocol-and-config-split.md)；本规格取代 [ADR 0009](../../../adr/0009-unified-config-and-stateless-worker.md) 中「一个 worker 进程固定一份统一配置」的约定，其余 worker 无状态、单任务串行、平台编排的结论继续有效。
