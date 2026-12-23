# 术语表

## 原始记录

`HistoryManager` 按追加顺序保存的 `user` / `assistant` / `tool` 消息，是构建上下文的唯一事实来源；摘要消息也存放在同一列表中，但不属于原始记录。

避免使用：原始历史、裸消息。

## 轮（LLM 轮）

以 assistant 消息计数：每条写入历史的 assistant 消息算一轮，正常路径下对应一次成功的模型返回（工具调用中间回复、最终纯文本回答），失败兜底写入的错误文本也占一轮；不以用户请求或 user 消息为单位。

避免使用：用户轮、请求轮（指代本定义时）。

## 记忆 i

裁剪 marker 中的指路坐标：i 是 `HistoryManager` 原始记录列表的下标（不含 system、含 summary），指向的全文仍保留在 history 中；模型用 `Recall` 工具按 i 读取原文，可再给 offset、length 取片段。

避免使用：消息 id（`Message.id` 与列表下标在 clear/load 后可能不一致）。

## 三开关全关

截断、摘要、历史召回三个开关都关闭时的上下文构建方式：`system` 提示词 + 历史直接拼接；构造期不装配 pruner/summarizer，也不注册 Recall 工具；history 中已有的 `summary` 消息按普通 user 消息发送，不丢弃；不做裁剪、摘要，也不做溢出检查。

## 截断模块（pruner）

三个上下文治理模块之一，对应开关 `context.truncation.enabled`，实现载体是 `pruner.py`；按字符阈值对所有 `role="tool"` 消息的 content 做统一的中间裁剪：保留头尾，中间用指向“记忆 i”的 marker 替代，不改写 history，且只在替换结果严格短于原文时替换。不区分最近轮与旧消息，单条消息的裁剪形态只取决于自身内容与历史下标，避免历史增长时已发送前缀变化、降低缓存命中率。

避免使用：旧 `ObservationTruncator` 的“截断”（预览+落盘，已删除）。

## 摘要模块（summary）

三个上下文治理模块之一，对应开关 `context.summary.enabled`，实现载体是 `summary.py`；把较早的完整轮次压缩成一条 `role="summary"` 的消息。无旧摘要走普通摘要，有旧摘要走增量摘要；内容由主 LLM 生成，失败时降级为只保留 role/id 的占位摘要。`replace` 记录本摘要直接遮蔽的消息 id 完整列表。输入按现有选区原样使用，不额外裁剪、不筛选；输出不设 `max_tokens` 硬上限，只由 prompt 要求精炼。开关关闭时不构造摘要器；history 中已有的 `summary` 消息按普通 user 消息发送，不丢弃。

避免使用：压缩（容易与裁剪混淆）。

## 普通摘要

`summarize(compression)`：没有旧摘要时，把压缩区交给主 LLM 生成结构化摘要；不修改输入消息。失败时生成只含被压缩消息 role/id 的降级摘要。

避免使用：首次摘要、全量摘要。

## 增量摘要

`summarize_incremental(previous, compression)`：有旧摘要时，把旧摘要与压缩区一起交给主 LLM 合并成一份新的完整摘要；冲突以更新的对话为准，删除过时或重复信息。失败时保留旧摘要原文，再追加新增消息的 role/id。

避免使用：增量合并、滚动摘要（指代本定义时）。

## 降级摘要

主 LLM 异常、返回空串或纯空白时生成的占位摘要：普通摘要只保留输入消息的 role 和 id；增量摘要保留旧摘要原文，再列出新增消息的 role 和 id；两者都带“已压缩、正文已省略”提示。降级摘要同样 append 进 history，不写 `metadata`；不判断拒答，也不校验小节或引用格式。

避免使用：兜底摘要、空摘要（降级摘要 content 非空）。

## 来源标注

摘要 prompt 要求每个关键点末尾标注的 `[id=N]`，N 是 `HistoryManager` 分配的消息 id，用于回溯该要点来自哪条历史消息；同一要点可并列多个标注。模型输出未标注时本轮不校验、不降级。

避免使用：引用编号、消息序号。

## 压缩区

摘要遮蔽后、保留区之前的消息，即本次送进普通/增量摘要函数的输入（增量摘要另含旧摘要）。触发摘要时压缩区非空；可见 assistant 数不足 2 时不摘要，不构造压缩区。

避免使用：待压缩区、旧消息区。

## 保留区

摘要模块划分出的、不参与本轮摘要、原样进入上下文的消息段。可见 assistant 数 A ≥ 2 时，`keep = min(context_summary_keep_rounds, A - 1)`，从倒数第 `keep` 条 assistant 开始到可见消息末尾；A < 2 时不摘要，全部可见消息保留。保留区可能以 assistant 开头，触发它的 user 请求在摘要里。

避免使用：完整保留区（旧的“从最近 user 开始”含义）、近期上下文。

## 动态让出

摘要触发且可见 assistant 数 A 不超过 `context_summary_keep_rounds` 时，保留轮数取 `A - 1` 而不是 `A`，让出最旧的一轮；A 大于该配置时仍保留 N 轮。用于避免空压缩区和保留区自身超阈值时的空摘要。

避免使用：保留区收缩、自动降轮。

## 摘要区间

本次送进摘要函数的内容：增量摘要为旧摘要 + 压缩区，普通摘要为压缩区；与保留区不重叠。

避免使用：压缩区（指代含旧摘要的完整输入时）。

## 锚点

最近一次主循环成功请求的真实 `prompt_tokens`，以及该次 build 结束时 history 快照的最大消息 id（空 history 为 -1）；clear/load 后清空。摘要触发判断以锚点为已知总量，只估算其后的新增消息。`record_prompt_tokens(result, prompt_tokens)` 从构建结果读取边界与历史版本，版本不匹配时忽略本次记录。

避免使用：基线（与旧的 `_history_token_count` 混淆）、计量起点。

## 历史版本

`HistoryManager.revision` 的当前值，只在 clear/load 时递增；每次 build 把结束时的 revision 写进 `ContextBuildResult.history_revision`，用于判断构建结果与当前历史是否同源、锚点是否失效。

避免使用：版本号（单独称，会与消息 id 混淆）、revision（裸称）。

## 上下文构建结果

一次 `ContextBuilder.build()` 的完整独立返回：`ContextBuildResult`，冻结 dataclass，含 `messages`、`labels`、`summary`、`history_revision`、`history_max_id`。调用方只消费这个结果，不再读取构建器的内部状态（已删除 `take_*()`）。摘要结果随本次 build 返回，无摘要时为 `None`。

避免使用：构建快照、上下文包、ContextPacket（旧 GSSC 模型）。

## 调用 usage

供应商在一次真实模型调用里返回的用量字典（适配器解析后的 `input_tokens`、`output_tokens`、`total_tokens`、`cache_hit_tokens`、`cache_hit_available`）。空 dict 表示调用发生了但供应商没回 usage；`None` 表示没有发生真实调用。

避免使用：usage（裸称，会与运行状态、上下文用量混淆）。

## 运行状态（RunState）

`agents/agent/state.py` 的 `RunState`，一次 `run` 内全部事件事实的唯一累计者：`__call__(event)` 用模式匹配消费事件，`LLMFinished` 记模型用量与单次输入归因（`phase` 为 `main` 时另记主循环工具请求次数）、`SummaryFinished` 记摘要次数与摘要用量/输入、`ToolCallFinished` 按工具名/执行状态/失败原因记调用结果，其余事件忽略；只累计基础事实，可推导的统计指标不重复维护。每次 `run` 新建，不挂 agent、不提供 `reset()`；作为运行级 `emit` 的第一个消费者先于外部监听者收到事件，`total_tokens` 供运行期间判断预算，`snapshot(*, final_text, status, steps, duration_seconds)` 生成唯一 `RunResult`（复制容器，与状态不共享可变对象）。

避免使用：运行用量、用量统计、上下文用量归因（均为已删除的记账类）。

## 运行用量（TokenUsage）

`agents/agent/run.py` 的冻结 dataclass `TokenUsage`，一次运行结束后对外暴露的模型用量纯数据：`input_tokens`、`output_tokens`、`total_tokens`、`cached_tokens` 与 `cache_hit_available`（没有任何一轮带 usage 或某轮缺缓存字段即为否），由 `RunState.snapshot()` 复制出来，不再提供累加方法。

避免使用：RunUsage、运行用量记账。

## 运行结果（RunResult）

`agents/agent/run.py` 的冻结 dataclass `RunResult`，一次运行结束后的完整结果：最终回答 `final_text`、结束原因 `status`（`RunStatus`，`str, Enum`，四值：`SUCCESS` / `ERROR` / `BUDGET` / `MAX_STEPS`，对应自然结束或未触上限、LLM 调用失败、token 预算耗尽、步数上限）、执行步数 `steps`、耗时 `duration_seconds`、运行用量 `usage`（`TokenUsage`）、上下文用量 `context_usage`（`ContextUsage`）与工具结果计数 `tool_outcomes`（`tuple[ToolOutcome, ...]`，按 `(tool_name, status, failure)` 分组、保持首次出现顺序）。`CodeAgent` 在运行结束处由 `RunState.snapshot()` 只构造一次：以 `AgentFinished` 事件分发，事件只带 `result`，Trace 的 `session_end` 由 `TraceRecorder` 从该结果取字段拼出现有 payload（`status` 按 `.value` 输出原字符串），`run()` 直接返回同一实例，worker 也只从它取值。

避免使用：运行记录、会话元数据（指代本对象时）、结束状态（过泛）。

## 单次输入归因（InputAttribution）

`agents/context/attribution.py` 的 `attribute_input(context, schemas, prompt_tokens)`：无状态函数，把一次请求的真实输入 token 用最大余数法按长度份额分配到类别（`CATEGORY_KEYS`：`system` / `tool_schema` / `user` / `assistant` / `tool_result` / `summary_message` / `summary_call` / `conclude_instruction`）与工具（按工具名汇总参数与结果的输入 token，工具调用 ID 到工具名的映射每次从 `context.messages` 里的 `tool_calls` 现算），返回冻结的 `InputAttribution(categories, tools)`。只处理输入 token 的分布、不跨请求累计；`prompt_tokens` 缺失或非正时返回全零归因。工具请求次数（按工具名计 `calls`，含未知工具与参数解析失败）不计入归因，由 `RunState` 从 `LLMFinished` 的 `phase` 与响应的工具调用计数。

避免使用：上下文用量归因、ContextUsageTracker、用量统计（裸称）。

## 上下文用量（ContextUsage）

`agents/agent/run.py` 的冻结 dataclass `ContextUsage`，运行结束时对外的输入 token 分布汇总：`categories`（类别 → 输入 token）、`tools`（工具名 → `ToolUsage(input_tokens, calls)`）与 `summary_calls`（摘要触发次数，触发即计数）。只由 `RunState` 跨请求累计后复制到快照，不再暴露 `to_dict()`；worker 上报形状由评测模块的纯函数转回。

避免使用：ContextUsageTracker、上下文用量归因。

## 工具结果计数（ToolOutcome）

`agents/agent/run.py` 的冻结 dataclass `ToolOutcome`，同一 `(tool_name, status, failure)` 工具调用结果的聚合计数：工具名保持事件原文（不 strip、不改大小写）、执行状态取 `ToolStatus`、失败原因取 `ToolCallFailure | None`、`count` 为次数。参数解析失败的调用（`ToolCallFailure.INVALID_ARGUMENTS`）在 `RunState` 里照常计数，是否跳过由消费方决定（worker 跳过）；未知工具同时是工具错误由消费方按状态与失败原因推导。

避免使用：工具调用结果（会与 `ToolCallResult` 混淆）、诊断计数、工具统计。

## 尾部估算

锚点之后、在实际发送视图（pruner 裁剪 + summary 遮蔽后）中出现的新增消息，加上本次 `extra_messages`，按实际发送 payload 的字符数 / 4 和 UTF-8 字节数 / 4 分别向上取整得到的两个 token 估算。

避免使用：未计量尾部（旧实现按 history 原文估算）、尾部 token。

## 双阈值

摘要触发条件：`锚点 + 字符估算 > context_window × compression_threshold`，或 `锚点 + UTF-8 字节估算 > context_window`，任一成立即触发。字符阈值用于常规压缩，字节阈值作为中文等非 ASCII 内容的窗口硬上限。

避免使用：双条件、两段阈值。

## 历史召回（recall）

三个上下文治理模块之一，对应开关 `context.recall.enabled`；不参与上下文构建，开关打开时由调用方的装配工厂把 `Recall` 工具注册进工具注册表，让模型按 `HistoryManager` 下标（可再给可选偏移与长度）主动取回原始消息。开关关闭时不注册该工具，模型看不到也无法调用。

避免使用：历史找回、检索、回忆。

## 上下文管理器

本项目指 `agents/context/history.py` 的 `HistoryManager`，负责原始记录与摘要的存储；不新增 `ContextManager` 门面。

避免使用：上下文构建器（builder 是另一个东西）。

## 统一配置

全项目唯一的配置数据模型（`Config`），覆盖 `llm`、`agent`、`tools`、`context`、`security`、`trace`、`worker` 七段；`Config()` 同时提供默认值，通用 `load_config` 仍可从本地 YAML 加载。worker 不再加载 agent YAML：生成任务由 AgentLab 按 `agent_config_id` 下发配置，worker 以 `Config()` 默认值为底只覆盖平台能表达的字段；worker 本地只加载 worker 配置。`experiment`、`arm`、`dataset`、`split`、`limit`、`workers`、判分与汇总属于实验平台，不在统一配置内。

避免使用：消融配置（指代统一配置时）、项目配置（过泛）。

## 构造期装配

按配置在构建 agent 时决定创建哪些组件：开关关闭就不实例化 pruner/summarizer、不注册工具、不接入对应流水线；运行期不再用 if 短路。装配入口是工厂函数，组件全部由调用方装配好后注入 `CodeAgent`。

`CodeAgent` 本身不做任何装配：它只接收已装配好的 `context_builder`、`tool_runtime` 与可选的 `listeners`（事件监听者列表），历史统一从 `context_builder.history` 取，不再持有 `Config`，也不再持有 `trace_logger`。装配顺序（`session_start` 事件、Trace 记录器、Recall 注册等）由调用方负责；`build_context_builder` 仍是上下文组件唯一工厂，Trace 由调用方按 `config.trace` 就地构造 `TraceLogger` 并以 `TraceRecorder` 包装后放进 `listeners`。运行统计不靠装配：每次 `run` 自建 `RunState` 作为第一个消费者。

避免使用：功能开关（指代运行期分支时）、运行期开关。

## 上下文治理模块

截断、摘要、历史召回三个独立模块，分别由三个配置开关控制；构造期按开关装配：截断（pruner）与摘要（summarizer）只在开启时实例化并接入 builder；历史召回开关由各调用方自己的装配工厂读取，开启时把 `Recall` 作为普通工具注册进工具注册表（上下文构建工厂不产出 `Recall` 工具）；关闭即不装配，不在运行期用 if 短路。

## 工具注册表

`ToolRegistry`：持有工具集合与熔断器，提供大小写不敏感的查找、注册与执行。调用方各自构造实例；模块级共享实例已删除。

避免使用：全局注册表、registry（裸称）。

## 工具运行时

`ToolRuntime`（`agents/tools/runtime.py`）：持有已装配好的工具注册表，负责工具 schema 生成、参数 JSON 解析、注册表查找、参数类型转换、执行，以及产出工具调用结果；唯一调用入口 `run_tool_call(ToolCall)`，内部顺序固定，不拆公开的准备/执行两步，也不暴露注册入口（注册在调用方对注册表做）。`CodeAgent` 只注入它，负责调用时机、事件分发与历史回写。

避免使用：工具执行器、工具工厂、调用器。

## 工具响应

`ToolResponse`（`agents/tools/response.py`）：工具自身执行一次产生的结果，含状态（成功/部分成功/错误）、给模型读的文本、结构化数据、错误信息、统计与上下文。它是工具作者面对的对象，不表示「Agent 发起了一次调用」。

避免使用：工具结果（会与工具调用结果混淆）、执行结果。

## 工具调用结果

`ToolCallResult`（`agents/tools/result.py`）：工具运行时发起一次工具调用后的完整结果，只有三个字段——状态、已渲染好的模型可见文本 `model_text`、失败原因。工具响应在构造时被压平进它：状态照抄，文本按既有前缀规则渲染，载荷（数据/统计/上下文）丢弃。历史消息、`ToolCallFinished` 事件与 Trace 都取它的 `model_text`，worker 诊断取它的状态与失败原因。

避免使用：工具结果（裸称）、调用结果（裸称，会与工具响应混淆）。

## 调用级失败

`ToolCallFailure`：工具调用结果里的失败原因枚举，五值——工具自身报错、参数非法、无注册表、未知工具、执行异常。不变量：失败原因为非空当且仅当状态是错误。它替代了过去靠渲染文本反推失败的做法（如字符串里找「未找到工具」）。

避免使用：错误类型（过泛）、错误码（那是 `ToolErrorCode`，另一层）。

## 元数据缓存

`Read` 工具描述与类文档中的旧表述（「自动获取文件元数据」「缓存元数据到 ToolRegistry」）。实现已无此行为：只读取文件内容并返回行数与字节数。因被行为基线的黄金记录冻结，原文保留。

避免使用：元数据通道、乐观锁（指代当前实现时）。

## 安全模型

应用层安全是一层判定加一个内核围栏：`SecurityState`（三档 preset + 读/写 grant）派生 `AccessPolicy`，`decide` 返回 `allow` / `ask` / `deny`；文件工具按它判定，Bash 从同一策略取读写根交给 Landlock/bwrap。`path_guard` 与 `kernel_sandbox` 两个开关在构造期装配；eval worker 不接入应用层安全模块，容器隔离是唯一安全边界。

避免使用：双层安全、双重安全、双保险（指代本定义时）。

## 工作区

agent 处理代码的目录，作为 `AccessPolicy` 的工作区边界：沙箱可写根、文件工具相对路径基准、Bash 执行目录都取它。

避免使用：项目目录、项目根（指代工作区时；代码标识符 `project_root` 保持不变）。

## preset

`SecurityState` 的内部档位标识（plan / build / trusted），映射到 `AccessPolicy` 的 `read_all`、`write_allowed`、`approval_allowed`。已删除的 `AgentMode` 与 `SandboxMode` 不再使用。

避免使用：模式枚举、AgentMode（指代新模型时）。

## 授权目录（grant）

`SecurityState` 中保存的目录级授权；读、写两份集合互相独立，写授权不自动包含读授权，工作区根由工作区本身提供、不算授权目录。`decide` 用它们放行工作区外的访问，Bash 的内核写根也包含它们。

避免使用：权限路径（旧称）、授权路径、白名单目录、批准目录。

## 运行事件（AgentEvent）

`agents/agent/event.py` 里 7 个冻结 dataclass 之并：`LLMDelta`（流式增量，`kind` 为 `thinking` / `content` 加 `text`）、`LLMFinished`（带 `LLMResponse`、`phase` 与 `attribution`），`SummaryFinished`（带 `SummaryOutcome`）、`ToolCallStarted`（`tool_call_id`、`tool_name`、`args`）、`ToolCallFinished`（带 `ToolCallResult`）、`ErrorOccurred`（`message`）、`AgentFinished`（带 `RunResult`），每条显式带 `run_index`、`step`、`timestamp` 三个公共字段。事件只带结果对象，不携带 agent 名称，也不再是 `type` + `data` 字典；`AgentEvent` 只是标注用的 `Union` 类型别名，没有基类。

避免使用：流式事件、StreamEvent、事件类型枚举。

## 事件监听者（listener）

`CodeAgent` 构造参数 `listeners` 里的可调用对象，签名 `(event: AgentEvent) -> None`；`run()` 内的运行级 `emit` 先把事件交给新建的 `RunState`，再逐个调用外部监听者，任一监听者抛异常直接向上传播、运行失败。监听者负责自己的映射与状态，调用方负责装配（`listeners=[TraceRecorder(logger)]`）；Worker 不再注册统计监听者，直接从 `RunResult` 推导报表。

避免使用：回调、hook、订阅者。

## Trace 记录器（TraceRecorder）

`agents/observability/trace_recorder.py` 的 `TraceRecorder`，持有 `TraceLogger` 的事件监听者，负责把 `AgentEvent` 映射成既有 trace event 名与 payload：`LLMFinished` → `model_output`、`SummaryFinished` → `summary`、`ToolCallStarted` → `tool_call`、`ToolCallFinished` → `tool_result`、`AgentFinished` → `session_end`；`LLMDelta` 与 `ErrorOccurred` 不写 trace。payload 字段与既有一致（含 `run_index`），收尾路径的 `model_output` 多一个 `reasoning_content=None`。

避免使用：TraceLogger（指代本适配器时；`TraceLogger` 只是落盘器）。

## 思考

模型返回的 `reasoning_content`，通过 `LLMDelta`（`kind="thinking"`）与 `LLMFinished`（`response.reasoning_content`）事件暴露给调用方；不是 agent 的工具调用计划，也不是运行轨迹。

避免使用：推理过程、思维链。

## 技能

一个目录，目录下的 `SKILL.md` 用 YAML frontmatter 声明 `name` 与 `description`。`SkillLoader` 从给定目录加载元数据与正文，并支持重新扫描。

避免使用：skill（代码标识符除外）、知识包、提示词模板。

## 路径锁

写工具按目标文件实路径取的进程内互斥锁。同一路径的写入串行执行，不同路径互不影响。

避免使用：文件锁（会与跨进程文件锁混淆）、写锁。

## BOM 保真

读文件时把 UTF-8 BOM 当可剥离前缀，模型看到的内容不含 `U+FEFF`；写回时按该文件原有的有无恢复。新文件是否带 BOM 由写入内容自身决定。

避免使用：BOM 处理、编码保真。

## 换行风格

一个文件既有内容使用的行尾序列（`\r\n` 或 `\n`）。只有编辑工具会把替换文本里的 `\n` 对齐到该文件的风格，写入工具原样写。

避免使用：行尾、换行符处理。

## 原子写（已废弃）

旧实现所指的「临时文件 + rename」。当前文件工具直接覆盖目标文件，不再有临时文件，也不承诺崩溃后完整性；相关讨论一律用「路径锁」与「文本保真」。

避免使用：原子替换、安全写入。

## AgentLab（实验平台）

MyCode 之外的编排系统，AgentLab 是它的名字：负责数据集、实验/臂、任务队列、并发、判分调度与汇总；MyCode 只作为 worker 执行单实例任务。本地不保留数据集加载、批量并发、续跑、判分与汇总代码。

避免使用：评测框架（会与已删除的本地 harness 混淆）、调度器（过泛）。

## worker

MyCode 的无状态执行单元：从 AgentLab 的任务队列领取单实例任务，按任务类型交给执行器，在容器里运行工具或调用官方 harness，返回单实例结果；不持有本地实验记录或续跑状态。一个 worker 进程固定一份本地 worker 配置，进程内一次只执行一个任务。

避免使用：agent runner。

## worker 配置

worker 启动时本地加载的配置：平台连接、`worker_id`、claim 等待时间 `wait_seconds`、执行器开关、容器参数与任务超时；不含 agent 行为。实现载体是 `worker/config.py`，仍是 worker 唯一的本地 YAML。

避免使用：运行配置（过泛）。

## agent 配置（智能体配置）

定义 agent 行为的配置，由 AgentLab 配置库按唯一编号（`agent_config_id`）维护。worker 不再接受本地 agent 配置；每个生成任务 claim 后由 runtime 按编号从 `GET /api/agent-configs/{id}` 现取（不缓存），并以 `Config()` 默认值为底只覆盖平台能表达的 `tools`、`window`、`compression_threshold`、`truncation`、`summary`、`recall`。模型、`base_url`、提示词、`max_steps` 等平台不提供的字段一律用 `Config` 默认值，API key 仍只读环境变量。`path_guard`、`kernel_sandbox` 与未知字段宽松忽略；已知字段类型或取值非法视为配置无效。判分任务不读配置，`agent_config_id` 为 `null`。

避免使用：智能体参数、模型配置（指代整个 agent 行为时）。

## 心跳

worker 执行任务期间周期性调用 `POST /api/tasks/{id}/heartbeat` 续租，请求携带 `worker_id` 与本次任务的 `attempt`；只续租，不携带进度。心跳被 404/409/410 或不可重试错误终止后，worker 继续跑完当前执行但不提交结果，随后领取下一条任务。

避免使用：进度上报（本轮不做）。

## 执行器（executor）

worker 内按任务类型分派的执行单元，实现载体是 `worker/executors/`：`swebench_generate` 在容器里生成补丁，`swebench_judge` 调用官方 harness 判分，`safety` 目前只留占位。一个 worker 进程可启用多个执行器，claim 时上报自己支持的执行器类型。

避免使用：工具（会与 Agent 的工具混淆）、job runner。

## 任务

AgentLab 下发给 worker 的单实例工作项，信封含 `task_id`、`agent_config_id`（判分任务为 `null`）、执行器类型（`swebench_generate` / `swebench_judge`）、`payload`、`attempt` 与 `lease_seconds`。生成任务的载荷是 16 字段 SWE-bench 实例记录（不含金标 `patch`），判分任务的载荷在此基础上带 `model_patch`。粒度为单个 `instance_id`。

避免使用：job、批次（指代单实例时）。

## 尝试编号（attempt）

平台每次把任务分配给 worker 时授予的递增编号，从 1 开始、上限 3；worker 必须在 `heartbeat` 与 `complete` 请求体中原样回传。它是这次执行是否仍是任务主人的凭据：小于当前值返回 410，旧执行的结果必须丢弃；大于当前值返回 409。租约到期后 `attempt < 3` 可被重领并递增，`attempt = 3` 到期落 `exhausted`。

避免使用：重试次数（会与 worker 客户端重试混淆）、lease id。

## 等待时间（wait_seconds）

worker 在 `claim` 请求体中声明的长轮询挂起上限（秒），取值 0–60，缺省 30；0 表示短轮询。平台可提前返回，超时仍无任务时返回 204。worker 配置字段与请求字段同名，取代原来的 `claim_poll_timeout`。

避免使用：轮询间隔（指代 claim 挂起上限时）、poll timeout。

## 结果

worker 交回 AgentLab 的执行结果。协议层由 `complete` 请求体顶层的 `worker_id`、`attempt`、`status` 与 `result` 组成：`status`（`ok` / `error`）是任务终态的唯一来源；`result` 只放执行器产出的字段，不再含 `status` 或 `agent_config_id`。生成任务的 `result` 含 `instance_id`、`model_patch`、错误、步数与用量、`diagnostics` 与 `context_usage`，不含 `resolved`；判分任务的 `result` 含 `instance_id`、`resolved`、`FAIL_TO_PASS` / `PASS_TO_PASS` 摘要、报告与日志路径。失败结果同样带 `instance_id`。两类结果都不带 `experiment`、`arm` 等平台字段；平台据此汇总。

避免使用：预测（指代包含诊断的完整结果时）、报告。

## worker 诊断

单实例生成结果里的 `diagnostics`：由 `eval/worker_diagnostics.py` 的纯函数 `build_diagnostics(result)` 从 `RunResult.tool_outcomes` 推导四项调用计数（`tool_calls`、`bash_calls`、`unknown_tools`、`tool_errors`），不再注册事件监听者；`context_flags`、`tools`、`cache_hit_available` 由 `run_task` 拼入。参数解析失败（`INVALID_ARGUMENTS`）的调用跳过不计；`context_usage` 上报形状由评测侧纯函数从 `ContextUsage` 转回；不再统计测试运行次数与编辑文件集合。

避免使用：性能分析数据、agent 指标。

## 消融臂（arm）

实验平台里的一组 Agent 配置（工具、上下文开关、安全开关、提示词等）的命名组合；MyCode worker 只执行其中一份配置，不知道臂的语义。

避免使用：实验组（过泛）、配置档。

## 废弃模块

运行时入口（`worker` 与容器评测路径）和测试都不再引用的模块；删除后不保留兼容层、旧字段分支或回退路径。

避免使用：废弃代码、遗留模块（指代本定义时）。

## 框架原生

以 `40d5ba6 "引入框架"` 为分界的 HelloAgents 原始代码；此后新增的代码和对框架文件的修改都算本项目自研。

避免使用：框架代码（会把本项目对框架文件的改造也算进去）。

## 本地自建评测（已废弃）

旧评测路径：不依赖 SWE-bench 实例镜像与官方 harness、在宿主机临时仓库里运行 Agent 并自行按 `FAIL_TO_PASS` / `PASS_TO_PASS` 判定的方式，实现载体是 `agent_runner`、`harness`、`judge`、`run_eval` 与 demo 实例；已删除，正式评测一律走 SWE-bench 容器路径。

避免使用：本地评测（会与“在本地跑容器评测”混淆）、本地 harness。

## 本地消融编排（已废弃）

旧 `eval/run_ablation.py`、`eval/run_predictions.py`、`eval/ablation_config.py` 等本地批量/单臂实验入口；数据集、并发、续跑、判分与汇总已移交实验平台，相关配置与代码删除。

避免使用：本地评测（会与“在本地跑容器评测”混淆）。

## 子代理（已废弃）

旧框架的 `TaskTool` 与 `run_as_subagent` 路径，入口只有 docstring、没有实现；已随框架工具删除，现无对应能力。

避免使用：子代理任务、Task 工具。

## TodoWrite（已废弃）

旧框架的任务列表工具；从未注册给 CodeAgent，已删除。

避免使用：待办工具、任务列表。

## DevLog（已废弃）

旧框架的开发日志工具；从未注册给 CodeAgent，已删除。

避免使用：开发日志工具。

## 函数工具（已废弃）

旧框架在 `ToolRegistry` 里直接注册 Python 函数的简化入口；CodeAgent 只用 `Tool` 对象，已删除。

避免使用：函数注册、简化注册。

## 可展开工具（已废弃）

旧框架把单个工具展开成多个子工具的机制（`expandable`、`AutoGeneratedTool`）；现无工具使用，已删除。

避免使用：展开工具、子工具。

## 异步生命周期（已废弃）

旧框架的事件钩子与异步执行接口（`lifecycle` 模块与 `async_enabled` 等配置）；从未接入 CodeAgent，已删除。

避免使用：生命周期钩子、异步 Agent。

## 终端审批（已废弃）

旧框架的 `ConsoleApprovalHandler` 终端交互审批；已删除。

避免使用：控制台审批、CLI 审批。

## Web 入口（已废弃）

原浏览器交互入口（`agents/web/`、`main.py`、`agents/__main__.py` 等）已删除；当前只保留核心代码与 worker/eval 路径，后续功能按需加回。

避免使用：web 模式、浏览器入口、Web 审批。

## 流式事件（已废弃）

`agents/core/streaming.py` 的 `StreamEvent`（`type` + `timestamp` + `agent_name` + `data` 字典）与 `StreamEventType` 枚举、`CodeAgent.stream_run` 生成器入口，以及 `CodeAgent` 的 `trace_logger` 参数与 `_log` 私有埋点；已删除，改为冻结事件对象与 `listeners` 分发，Trace 由 `TraceRecorder` 接管。

避免使用：StreamEvent、StreamEventType、stream_run、AGENT_FINISH/TOOL_CALL_START/TOOL_CALL_FINISH/LLM_CHUNK/THINKING/ERROR 事件名。

## 运行用量（RunUsage）（已废弃）

`agents/agent/run.py` 的可变记账类 `RunUsage`；已删除，模型用量由 `RunState` 消费 `LLMFinished`/`SummaryFinished` 累计、快照为冻结的 `TokenUsage`。

避免使用：RunUsage、运行用量记账。

## 上下文用量归因（ContextUsageTracker）（已废弃）

`agents/context/usage_tracker.py` 的 `ContextUsageTracker` 及其 `begin_request` / `commit_request` / `abort_request` 协议；已删除，单次请求归因改为无状态函数 `attribute_input`，跨请求累计由 `RunState` 负责。

避免使用：ContextUsageTracker、usage_tracker、上下文用量归因。

## Worker 诊断监听者（WorkerDiagnostics）（已废弃）

`eval/worker_diagnostics.py` 的 `WorkerDiagnostics` 事件监听者；已删除，Worker 不再注册统计监听者，改由纯函数 `build_diagnostics(result)` 从 `RunResult.tool_outcomes` 推导四项计数。

避免使用：WorkerDiagnostics、诊断监听者。

## 行为基线

为后续重构固定外部可观察行为的一组测试：用固定回复的假模型在进程边界运行 agent，比较每次发给模型服务的请求是否与冻结记录一致。只覆盖模型请求，不固定内部类、接口、目录，也不覆盖 worker 协议、文件系统副作用、运行事件、trace 与退出码。

避免使用：基线（单独指代本概念，会与「锚点」条目里的旧 token 计量混淆）。

## 模型请求（基线契约）

基线入口运行期间发往模型服务的每一次请求，包含主循环调用与摘要等所有模型调用；契约只看 JSON body 与调用顺序，不看 method、路径与非敏感 header。

避免使用：模型调用（指代本契约时，它容易被理解成 Python 方法调用）。

## 基线入口

仅测试使用的进程入口，负责把场景装配到当前实现上并启动 agent。稳定的是它的命令行、场景格式与黄金记录；入口内部 import 哪些类、如何组装和调用可以随重构重写。

避免使用：测试驱动（指代本入口时，它不是可随意改契约的普通测试代码）。

## 场景

基线自有格式的输入描述：任务、工作区夹具、开关、审批脚本与假模型回复脚本。它不属于项目的 agent 配置格式，由基线入口翻译成当前实现需要的配置。

避免使用：用例（指代本输入文件时）、agent 配置。

## 假模型

本地启动的 OpenAI 兼容 HTTP 服务，按场景脚本逐次返回固定回复（正文、工具调用与 usage），并记录收到的请求。摘要调用与主循环调用共用同一个假模型。

避免使用：mock LLM（指代本进程时）、录制回放模型。

## 审批脚本

场景中按顺序给出的固定审批决策（批准或拒绝），由基线入口注入；审批交互本身不属于契约，只通过它是否改变后续模型请求来观察。

避免使用：自动审批、审批回调。

## 黄金记录

从当前实现录制、经人工审阅后入库的规范化请求体序列。测试按固定规则归一后做完整结构化相等比较，不做逐场景掩码；只有确认要改变行为时才用显式重录更新并审阅 diff。

避免使用：快照（泛指任意序列化输出时）。

## 固定规则归一

全局仅替换已知易变类别的值（临时工作区路径、时间戳、随机 id），其余字段严格比较；场景通过夹具避开环境相关的命令输出，不提供单场景的掩码规则。

避免使用：脱敏（指代本归一规则时）。

## 模型调用（invoke / stream）

`HelloAgentsLLM`（以及适配器基类 `BaseLLMAdapter`）只有两个模型调用接口：`invoke()` 一次性返回一次非流式调用的完整结果 `LLMResponse`，`stream()` 返回 `LLMStreamChunk` 迭代器。两者都接受可选的 `tools`（`None` 或空列表表示不启用工具调用，请求里不带 `tools` 与 `tool_choice`）和 `tool_choice`（默认 `"auto"`），非空工具列表即按 OpenAI Function Calling 请求；不再区分「普通调用」与「带工具调用」两套接口。

避免使用：普通调用、带工具调用（指代两套接口时）、invoke_with_tools、stream_invoke_with_tools。

## 模型调用结果（LLMResponse）

`LLMResponse`（`agents/core/llm_response.py`）：一次模型调用的完整结果，非流式、带工具调用、流式 `DONE` 三种路径共用同一份定义，字段固定为 `content`（SDK 无正文时归一为 `""`）、`model`（优先取响应里的模型名，缺失时回退客户端配置的模型）、`tool_calls`（没有工具调用时为 `[]`）、`usage`（没有 usage 时为 `{}`）、`latency_ms`、`reasoning_content`、`finish_reason`。不存在工具专用的响应类型，字段口径在适配器的统一解析里定死。

避免使用：工具调用响应、LLMToolResponse、LLMToolResponse.content 为 None 的口径。

## 流式增量 / 完整结果

流式模型调用一次返回一串 `LLMStreamChunk`：`THINKING` 与 `CONTENT` 切片是**流式增量**，只在 `text` 里携带本次增量正文或思考，`result` 为 `None`；`DONE` 切片是**完整结果**，`text` 为空，`result` 是 `LLMResponse`（正文、`tool_calls`、`model`、`usage`、`latency_ms`、`reasoning_content`、`finish_reason`）。结构化字段只在完整结果里，调用方不自行拼接累计正文或推理。

避免使用：累计字段（指 DONE 的扁平拷贝）、chunk 快照。

## 已废弃

本轮删除、不再维护的概念或实现；GLOSSARY 保留一行说明，新文档和代码中不得再用该词指代现存能力。

避免使用：弃用（与 Python deprecation 混淆）、过时（含义过宽）。
