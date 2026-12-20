# Spec: 统一的运行事件与监听者消费

## 问题

运行期的可观测性（Trace 记录与 worker 诊断）都写在 `CodeAgent` 主循环里：Trace 靠私有 `_log` 在 6 处现拼 payload 字典，诊断只能靠外部消费 `stream_run` 生成器。结果是新增一个消费者就要改主循环、重复写一遍埋点；对外事件是 `type` + `data` 字典，消费方靠键名与字符串判定，看不清有哪些合法事件；`run()` 也只是一层消费生成器的壳。

## 方案

`CodeAgent` 不再自己写 Trace，改为在运行过程中产出统一的冻结事件对象，并按顺序分发给调用方装配的监听者；`run()` 直接返回运行结果。Trace 记录与 worker 诊断各自成为监听者，埋在 agent 里的重复埋点删除。

## 用户故事

1. 作为调用方，我想要在构造 agent 时装配任意多个监听者，以便不改 agent 就能接上自己的消费逻辑。
2. 作为 Trace 维护者，我想要 Trace 的写入由独立监听者负责，以便主循环里不再出现 payload 拼装。
3. 作为评测方，我想要 worker 诊断作为监听者接入，以便诊断与 Trace 用同一份运行事件而不各读一份。
4. 作为维护者，我想要事件类型是显式的冻结对象，以便“有哪些合法事件、各带什么字段”一眼看完而不靠字典键。
5. 作为调用方，我想要一次运行结束后直接拿到运行结果，以便不必先消费一遍事件流再取出结果。
6. 作为维护者，我想要模型可见行为、Trace 内容与诊断统计与改动前一致，以便现有行为基线和结果记录继续通过。

## 实现决策

- 事件集合固定为 7 个冻结 dataclass，每条显式写出三个公共字段：`run_index`（agent 自增的运行序号，每次运行递增）、`step`（当前步）、`timestamp`。不设基类；`AgentEvent` 只是供标注用的 `Union` 类型别名。事件不携带 agent 名称。
- 业务字段：`LLMDelta`（`kind` 为 `thinking` / `content`，加 `text`，每次流式切片一条）、`LLMFinished`（带 `LLMResponse`，主循环与收尾共用同一事件）、`SummaryFinished`（带 `SummaryOutcome`）、`ToolCallStarted`（`tool_call_id`、`tool_name`、`args`）、`ToolCallFinished`（`tool_call_id`、`tool_name`、带 `ToolCallResult`）、`ErrorOccurred`（`message`）、`AgentFinished`（带 `RunResult`，一次运行只发一条）。
- 监听者协议：可调用对象，签名 `(event: AgentEvent) -> None`。构造参数 `listeners` 缺省为空（不装配即无消费者）。`emit` 按注册顺序逐个调用；监听者抛异常直接向上传播并中止本次运行，不吞异常、不隔离失败。
- `run(self, input_text: str) -> RunResult` 不再接受额外关键字参数；删除 `stream_run` 生成器、构造参数 `trace_logger` 与私有 `_log`，删除旧的流式事件模块。
- `RunUsage` 与 `ContextUsageTracker` 不是监听者，仍由 `run` 内部调度记账，用量与归因口径不变；事件只携带结果对象，不携带用量记账动作。
- Trace 由新适配器 `TraceRecorder`（持有 `TraceLogger`）接管，映射固定：`LLMFinished` → `model_output`、`SummaryFinished` → `summary`、`ToolCallStarted` → `tool_call`、`ToolCallFinished` → `tool_result`、`AgentFinished` → `session_end`；`LLMDelta` 与 `ErrorOccurred` 不写 Trace。payload 的键集合与取值口径与改动前逐字一致（含 `run_index`），唯一新增是收尾路径写出的 `model_output` 多一个 `reasoning_content=None`。
- `session_start` 仍由构造 Trace 的调用方在构造 agent 前写出；Trace 收尾 `finalize` 也归调用方，agent 不做 Trace 生命周期管理。
- `WorkerDiagnostics` 改为可调用（类名不变），统计规则不变：只看工具调用完成事件，参数解析失败不计入，四项计数照旧。
- 调用方装配：打开 Trace 的一侧把 Trace 记录器包成监听者传入；worker 装配一侧传入诊断监听者，并直接用 `run()` 的返回值作为运行结果。

## 测试决策

- Seam A（`CodeAgent.run()` 与监听者契约）：断言意图——`run()` 直接返回运行结果；一次含工具调用的运行里，监听者收到的各类事件按发生顺序成对出现且业务字段可取；每条事件带运行序号、步号与时间戳且运行序号随多次运行递增；监听者抛异常时运行失败、异常上抛；用量与上下文归因的记账结果不变。
- Seam B（Trace 落盘与装配方）：断言意图——Trace 的 event 名与 payload 键值对与改动前逐字一致（含运行序号），收尾路径的 `model_output` 多出 `reasoning_content`；会话起始事件仍只由调用方写；流式增量与错误事件不产生 Trace 记录；未装配 Trace 时不产生任何 Trace 调用。
- Seam C（worker 诊断与 run_task）：断言意图——诊断四项计数与“参数解析失败不计入”的规则不变；`run_task` 从 `run()` 的返回值取运行结果并拼出与改动前同形的结果记录。
- Seam D（行为基线）：断言意图——发往模型的请求序列与黄金记录一致。
- 不测：listener 的遍历实现细节；Trace 落盘器的 JSONL/HTML 内部格式与统计面板；流式增量的切片分批粒度。

## 不在范围

- 不把 `RunUsage`、`ContextUsageTracker` 改成监听者或迁出 `run`。
- 不保留生成器式流式入口（实时事件只能通过监听者回调获得，不能边跑边迭代）。
- 不改 Trace 落盘器的输出格式与统计面板，不改工作区/沙箱/上下文治理模块。
- 不改行为基线的场景、假模型与黄金记录。
- 不改 worker 上报字段名称与结果口径。

## 补充说明

- 术语见 `GLOSSARY.md`：运行事件（AgentEvent）、事件监听者（listener）、Trace 记录器（TraceRecorder）、运行结果（RunResult）。
- 取舍与背景见 `docs/adr/0022-run-events-and-listener-consumers.md`。
- 已知限制：收尾路径的 `model_output` Trace payload 比改动前多一个 `reasoning_content=None` 键；流式增量事件当前只有事件本身，没有持久化消费者；`run()` 不再能在运行途中边跑边取事件。
