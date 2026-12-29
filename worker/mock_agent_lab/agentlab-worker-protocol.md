# AgentLab 与 worker 通信协议（mock 参考实现）

协议以 AgentLab 仓库的 `contracts/README.md` 与 `contracts/openapi.yaml` 为准；这里只记录 mock 实现覆盖的范围。

## 任务信封

`POST /api/tasks/claim` 命中任务时返回 200：

```json
{
  "task_id": "...",
  "agent_config_id": "cfg",
  "executor": "swebench_generate",
  "payload": {},
  "attempt": 1,
  "lease_seconds": 60
}
```

- 生成任务的 `agent_config_id` 非空；判分任务不读配置，字段为 `null`。
- 生成载荷是 16 字段 SWE-bench 实例记录（不含金标 `patch`）；判分载荷是这 16 字段加 `model_patch`。
- `attempt` 每次领取递增，上限 3；`lease_seconds` 是本次租约时长。

## claim

请求体：

```json
{"worker_id": "host-123", "executors": ["swebench_generate"], "wait_seconds": 30}
```

- 只分配执行器在执行器列表中的任务。
- `wait_seconds` 缺省 30、范围 0–60；`0` 为短轮询，等待上限到达仍无任务返回 204。
- 租约到期且 `attempt < 3` 的任务可被重新领取；`attempt = 3` 到期后进入 `exhausted`。

## heartbeat

`POST /api/tasks/{task_id}/heartbeat`，请求体 `{"worker_id": "...", "attempt": 1}`。

- 只续租，不携带进度；成功返回 `{"lease_seconds": 60}`。
- 任务不存在 404；非领取状态或旧尝试 410；尝试编号大于当前或归属不符 409。
- 过期只在请求时惰性结算，mock 不运行后台扫描器。

## complete

`POST /api/tasks/{task_id}/complete`，请求体顶层只有：

```json
{"worker_id": "host-123", "attempt": 1, "status": "ok", "result": {}}
```

- `status` 为 `ok` 或 `error`，是任务终态的唯一来源；执行器字段全部放在 `result`。
- 结果校验：生成任务要求 `result.instance_id` 与任务载荷一致，`ok` 时 `model_patch` 为字符串（可为空）；判分任务 `ok` 时 `resolved` 为布尔值；错误提交同样要求 `instance_id`。校验失败返回 400 且不改变任务状态。
- 成功响应为 `{"accepted": true, "judge_task_id": "..."}`；无判分任务时 `judge_task_id` 为 `null`。
- 已完成任务在相同 `attempt` 与 `worker_id` 下重复提交返回 200 与同一 `judge_task_id`，不覆盖结果、不重跑校验；其余情况 410。
- 生成任务 `ok`（包括空补丁）自动入队判分任务；判分任务的 `agent_config_id` 为 `null`。

## agent 配置

`GET /api/agent-configs/{agent_config_id}` 返回：

```json
{"agent_config_id": "cfg", "config": {"tools": ["Read", "Bash"]}}
```

- mock 原样返回 seed 中保存的配置内容，不补齐默认值；未知编号返回 404。
- worker 负责校验内容与编号，并以 `Config()` 默认值为底只覆盖平台能表达的工具与上下文治理字段。

## mock seed

`--seed` 文件是单个对象，不再接受旧的任务对象或数组：

```json
{
  "agent_configs": {"cfg": {"tools": ["Read", "Bash"]}},
  "tasks": [
    {"agent_config_id": "cfg", "executor": "swebench_generate", "payload": {}}
  ]
}
```

- 任务载荷按 16/17 字段校验，未知字段与金标 `patch` 被拒绝。
- 结果文件继续落到 `--results-dir`，供单实例验收读取。
