# Spec: 解除 CodeAgent 对 Agent 基类的继承依赖

## 问题

`CodeAgent` 唯一的抽象基类替它读整份配置、自建历史管理器、上下文构建器与 Trace，并写 `session_start`。后果：不准备一份完整配置就构造不出 agent；装配时机与 `session_start` 藏在基类里，调用方看不出组件是谁建的、历史是否与上下文构建器同源；抽象层下只有一个子类，抽象方法与转发方法都是纯负担。

## 方案

删除该抽象基类，`CodeAgent` 成为独立的具体类：历史管理、上下文构建与 Trace 全部由调用方装配后传入，`CodeAgent` 只接收现成组件，不再接触配置。删除失去承载的抽象方法与转发方法。

## 用户故事

1. 作为调用方，我想要只装配并传入自己需要的组件，以便不必为构造 agent 准备一份完整配置。
2. 作为调用方，我想要在构造 agent 前控制 Trace 的会话起始事件，以便装配顺序掌控在我手里。
3. 作为调用方，我想要历史记录只有一个持有者，以便不必保证两个入参指向同一份历史。
4. 作为维护者，我想要一个没有基类的具体类，以便少读一层抽象并删掉无人调用的转发。
5. 作为维护者，我想要模型可见行为、运行事件与 Trace 记录内容与改动前一致，以便行为基线不动。

## 实现决策

- 删除基类模块。构造参数为 `name`、`llm`、`context_builder`、`tool_runtime`、`trace_logger=None`、`system_prompt`（缺省沿用现有默认提示词）、`max_steps=25`、`max_run_tokens=0`；不再接受配置对象与历史管理器，历史一律从 `context_builder.history` 取，`config` 不再是属性。
- `trace_logger` 为 `None` 即完全不开 Trace（等价于原先开关关闭）：不写事件、不做收尾。注入既可以是真实记录器，也可以是测试替身。
- 调用方装配顺序：构造历史管理器 →（按召回开关）注册召回工具 → 用现有上下文构建工厂得到构建器 → 按 Trace 设置就地构造记录器并写 `session_start`（payload 字段维持 `agent_name`、`agent_type`、配置 dump）→ 构造 agent。`session_start` 只由构造 Trace 的一方写，agent 的构造与运行都不再写它。
- 新旧替换只改装配主体，不新增装配工厂：上下文构建器仍只走现有工厂签名，Trace 由调用方就地构造。
- 删除：抽象 `run`（由具体入口取代）、`add_message`（调用点改用 `context_builder.history.append`）、`finalize_trace`（调用方直接调记录器的 `finalize()`）、`__str__`/`__repr__`。
- 保留为属性的有 `llm`、`system_prompt`、`name`、`tool_runtime`、`context_builder`、`trace_logger`、`max_steps`、`max_run_tokens`（现有断言与调用点直接读它们）。
- 测试侧新增共享装配 helper 模块，集中提供默认构建器与 agent 工厂；各处测试改用它，构造期注入构建器与 Trace 替身，不再在构造后给属性赋值。

## 测试决策

- Seam A（agent 行为，现有流式/非流式级测试改用共享 helper 装配）：断言意图——工具调用事件与历史回写、收尾链、运行结果、Trace 的会话结束与工具事件 payload 均与改动前一致；注入替身记录器时 agent 自己不写 `session_start`；未注入 Trace 时不产生任何 Trace 调用。
- Seam B（装配方，worker 装配入口与基线黄金记录）：worker 装配仍要求 Trace 关闭，且构造出的 agent 持有调用方传入的同一构建器/历史实例；基线黄金记录与模型可见请求序列不变。
- 不测：已删除方法的字符串表示与转发层调用；上下文构建工厂自身契约（由现有构建器测试覆盖）；Trace 统计面板。

## 不在范围

- 不改行为基线的场景、假模型与黄金记录。
- 不改上下文构建工厂签名与截断/摘要/召回三个治理模块。
- 不新增生产入口，不改变 baseline 与 worker 关闭 Trace 的既有约定。
- 不删除 Trace 记录器模块，不改其输出格式。

## 补充说明

- 术语：「构造期装配」条目已更新，见 `GLOSSARY.md`。
- 背景与取舍见 `docs/adr/0019-remove-agent-base-class-and-inject-components.md`。
- 已知限制：baseline 与 worker 两个生产入口都关闭 Trace，生产路径目前不构造 Trace 记录器，`session_start` 契约只对构造 Trace 的装配方生效；`config` 离开 agent 后，Trace 开关校验与提示词、步数、预算的取值全部由调用方在构造前完成。
