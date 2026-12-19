# 0019 取消 Agent 基类，组件由调用方装配注入

本次删掉 `agents/core/agent.py` 的 `Agent` 抽象基类，`CodeAgent` 变成独立具体类，构造签名为
`(name, llm, context_builder, tool_runtime, trace_logger=None, system_prompt=默认值, max_steps=25, max_run_tokens=0)`：
不再接受 `config` 与 `history_manager`，历史统一从 `context_builder.history` 取，`ContextBuilder`、`ToolRuntime`、
`TraceLogger` 的装配责任移交给调用方（`build_context_builder` 仍是上下文唯一工厂，Trace 由调用方按 `config.trace` 就地构造，
`session_start` 事件由调用方在装配 `trace_logger` 后、构造 agent 前写入）。同时删掉失去承载的抽象 `run` 与简单转发方法
`add_message`、`finalize_trace`、`__str__`/`__repr__`。

取舍在于「构造期装配」的归属：基类原本用 `config` 的开关替 agent 装配组件，好处是每个调用点一行构造，代价是 agent 与完整
`Config` 耦合、组件生命周期与谁写 `session_start` 都藏进基类。现在调用方必须自己装配（多写几行），换来 `CodeAgent` 的依赖
全部显式、`Config` 不再进入 agent、也不再有基类这一无子类的抽象层。这个决定难以回退：一旦调用方各自装配并注入，恢复基类
自建组件就要重新把所有调用点改回传 `Config`，并且重新定义「谁负责写 `session_start`」；没有上下文时也会费解为什么一个
具体 agent 不接受配置、历史来自 builder 而不是独立参数。
