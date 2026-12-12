实验平台与 worker 通信协议

mock AgentLab 只实现下面 3 个端点。worker 通过 claim 上报身份与执行器能力，执行期间心跳续租，结束后 complete 回传结果。

## 任务信封

```json
{
  "task_id": "8f3c...",
  "agent_config_id": "full",
  "executor": "swebench_generate",
  "payload": {},
  "lease_seconds": 60
}
```

- `agent_config_id`：任务使用的 agent 配置唯一编号。本轮 worker 只回显到结果与日志，不查配置库。
- `executor`：`swebench_generate` 或 `swebench_judge`。
- `payload`：生成任务是完整 SWE-bench 实例记录；判分任务是完整实例加 `model_patch`。

## POST /api/tasks/claim

请求：

```json
{"worker_id": "host-123", "executors": ["swebench_generate", "swebench_judge"]}
```

- 平台只分配 `executor` 在 `executors` 里的任务。
- 长轮询最多挂起 30s；有任务返回 200 + 任务信封，空返回 204。
- 同一任务在租约内不会被重复领取。

## POST /api/tasks/{id}/heartbeat

请求：

```json
{"worker_id": "host-123"}
```

- 只续租，不携带进度。
- 成功返回 `{"lease_seconds": 60}`。
- 404：任务不存在；409：任务不属于该 worker；410：租约已失效。

## POST /api/tasks/{id}/complete

请求：

```json
{"worker_id": "host-123", "status": "ok", "result": {}}
```

- `status` 为 `ok` 或 `error`；任务执行失败也走 complete。
- 成功返回 `{"accepted": true, "judge_task_id": "..."}`；生成成功后可能自动入队判分任务。
- 404：任务不存在；409：任务不属于该 worker；410：租约已失效。
- 已完成任务的重复提交返回 200，不覆盖已记录结果。

生成结果包含 `agent_config_id`、`model_patch`、状态/错误、步数与 token/usage、诊断与上下文用量；判分结果包含 `agent_config_id`、`resolved`、`FAIL_TO_PASS` / `PASS_TO_PASS` 摘要、`report_path` 与 `log_path`。

## 租约与失败

- 默认租约 60s，worker 默认每 10s 续租。
- 租约到期后任务标记 expired，迟到的心跳与 complete 返回 410；mock 不重新入队。
- worker 对网络错误/5xx 退避重试；对 4xx 不重试并以非零退出。
