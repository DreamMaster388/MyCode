# Spec: 安全模型重构（先删后建）

## 问题

“一次路径访问是否允许”在代码里有 5 个枚举、5 处判定或根推导、4 份状态副本；每加一个需求就叠一层适配，旧表示很少删除。plan、trusted、审批、权限面板、容器路径守卫、两个消融开关接入后，应用层策略与消费方、开关、状态、容器评测四处接缝各写一套，改一处要同时改多处。内核沙箱后端本身是干净的，问题集中在它之上。

## 方案

分两步交付。第一步删除内核沙箱后端以外的全部安全模型及其消费方，web 与 eval worker 在“无安全行为”下跑通，作为可验证基线；第二步用一份会话级状态、一份策略、一个判定函数重建 web 侧安全模型，plan/build/trusted 退化为三个 preset，审批与权限面板共用同一份状态。eval 仍不接入安全模块，只靠容器隔离；两个消融开关保留在 web 配置，留给后续安全评测数据集。

## 用户故事

1. 作为使用者，我想在 plan/build/trusted 之间切换后立即生效，以便不同任务用不同边界。
2. 作为使用者，我想在越界读/写时看到审批卡片并选择仅本次/永久允许/拒绝，以便不必离开对话去加路径。
3. 作为使用者，我想在权限面板看到已生效的授权目录并撤销，以便收回不再需要的访问。
4. 作为维护者，我想让“是否允许”只有一个状态、一份策略、一处判定，以便新增需求只改一处。
5. 作为维护者，我想让安全装配只发生在 web 这一条链上，以便两条入口不再各有一套。
6. 作为评测者，我想让 worker 完全不接安全模块，以便容器隔离是唯一安全边界。

## 实现决策

### 两步交付

- 批次 1 删除：路径身份与策略包、模式守卫、审批模型、安全装配、web 审批适配、eval 容器路径守卫、worker 安全字段、guard-off 臂，以及模式/权限/审批的全部前端入口。文件工具不做读写限制，Bash 无围栏，无模式、无审批、无权限状态；`AskUser` 作为通用工具保留。
- 批次 1 连 `security` 配置段一起删；结束时内核沙箱后端保留但未被任何入口调用，入参改为裸读写根。
- 批次 2 只重建 web 侧安全模型；web 的 `security` 配置段只含 `mode`、`path_guard`、`kernel_sandbox`（含 `backend`），不再有其他安全字段。

### 唯一状态

- 每个会话持有唯一的 `SecurityState`：preset + 读 grant + 写 grant。
- 页面快照、模式切换、审批授权、面板撤销都读写这一份；Agent 不持有安全状态，工具持有它的引用；不保留 mode/read_roots/write_roots 副本。
- 状态不落盘，切会话换对象，重启回默认。

### 一份策略与一处判定

- `AccessPolicy`：workspace、read_roots、write_roots、read_all、write_allowed、approval_allowed。
- 唯一判定 `decide(policy, kind, path) -> allow | ask | deny`；文件工具、Bash 根适配、审批都消费它。
- 路径身份统一 realpath；软链、`..`、尚不存在的写目标按真实身份判定，越界按路径分量比较。

### 三档 preset（语义沿用现状）

| preset | 可读 | 可写 | 越界 |
| --- | --- | --- | --- |
| plan | 工作区 + grant | 无 | 读审批；写拒绝 |
| build | 工作区 + grant | 工作区 + grant | 读/写审批 |
| trusted | 全盘 | 工作区 + grant | 读放行；写拒绝不审批 |

- 新会话默认 preset 来自 `security.mode`；切模式保留已有 grant。
- `path_guard=false`：文件工具不接策略，读写全放行、不产生审批。
- `kernel_sandbox=false`：Bash 不包装；开启时从同一 policy 取读写根，无可用后端 fail-closed。

### 审批与权限面板

- 只有 `ask` 进入审批；复用 `AskUser` 单题卡片，选项固定「仅本次/永久允许/拒绝」；审批依赖 `AskUser`，未启用时 fail-closed。
- once 只放行本次；always 把目标目录写入对应 grant；deny 或取消返回 `ACCESS_DENIED`。
- 权限面板只展示已生效 grant 并提供撤销；不再手动添加路径，添加接口删除，撤销沿用现有删除接口。
- 审批卡片与模式/面板变更沿用现有页面事件流与状态推送，不新增事件类型。

### eval

- worker 的示例 YAML 不写 `security` 段，结果无 `path_guard` 字段，容器内不做应用层路径校验；共享 schema 仍接受该段，但 worker 不消费。
- 两个开关与 `backend` 只留在 web 配置；未来安全评测数据集再设计 worker 消费，本次不做。

### 取舍

- 用“先把安全行为清零再重建”换一份可验证的干净底座，代价是批次 1 的安全空窗（见《补充说明》）。
- 用“eval 不接应用层安全”换 worker 的简单与容器隔离的单一事实来源，代价是容器内的路径边界不再由应用层兜底。

## 测试决策

- Seam 1 入口装配：web agent 的工具集合与 `AskUser` 注册；worker agent 的工具集合；两者都不再持有安全守卫；worker 结果无安全字段。
- Seam 2 Web 会话/HTTP：默认模式、切换、非法值、无工作区/运行中、会话隔离；审批 once/always/deny 的 grant 与工具结果；面板撤销后状态与后续访问；快照/SSE 字段。
- Seam 3 判定与消费方：三档 × 读写 × 界内/界外/软链/写目标不存在的 allow/ask/deny；五个文件工具共用同一判定；Bash 读写根来自同一策略；两个开关关闭后的行为；后端 fail-closed 与 Landlock 包装按新入参改写现有测试。
- 批次 1 基线：剩余 pytest 全绿；web 起服务首页 200；worker 用 fake sandbox 构造并跑通单实例执行。
- 本次不新增：真实 docker/镜像、真实 LLM、页面 DOM/CSS、真实 Landlock 内核集成。

## 不在范围

- worker 在容器内运行 agent、容器内内核沙箱。
- 安全评测数据集本身。
- 权限跨重启持久化、按文件粒度授权。
- 旧安全接口、配置与会话的兼容或迁移。
- 页面视觉改版（沿用现有结构与样式）。

## 补充说明

- 取代：`docs/sdlc/refactor/config/spec.md` 安全段中的双层装配与 worker 路径校验、`docs/sdlc/feat/sec-model-visual-ui/spec.md` 的权限添加入口、`docs/sdlc/feat/eval-container-path-guard/spec.md` 的全部容器路径校验；Web 审批（ADR 0007）继续有效。
- 术语：用户可见的 plan/build/trusted 继续叫「模式」，底层映射叫「preset」；审批产生的目录叫「授权目录（grant）」，不再叫「权限路径」。
- 已知限制：批次 1 的中间态没有任何应用层校验、Bash 无围栏，只在同分支内存在，合并前由批次 2 恢复；任一消融开关关闭都会让对应边界整体失效（plan 也不例外）。
- ADR：eval 只靠容器隔离的取舍建议单独记录，本规格只写约束。
