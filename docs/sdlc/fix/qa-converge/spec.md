# Spec: AskUser 批量提问与取消收敛

> 本规格修订《[AskUser 交互选择与页面审批](../../feat/selection-tool/spec.md)》的工具契约、选择卡片、事件与接口；工作区、会话、模式、权限面板、审批三档语义与 [ADR 0007](../../../adr/0007-web-approval-via-selection-tool.md) 继续有效。

## 问题

模型每次只能问一个问题，用户答完又冒出下一个，对话在“问答—再问”之间循环，迟迟不进入执行。用户看不出模型推荐哪个选项，只能逐项判断。点“取消”只得到一句普通字符串，模型可能把它当成答案继续追问。

## 方案

一次工具调用可以带多个问题，页面把整批问题展开在一张卡片里，用户逐题选择或输入后一次提交。每题第一个选项是模型推荐项，页面标「推荐」并默认选中。取消会让整批问题作废，模型收到工具错误；本轮不得重问同一问题，应继续工作或说明缺口。审批仍是单题，复用同一张卡片与提交接口，三档语义不变。

## 用户故事

1. 作为使用者，我想让模型一次把所有要拍板的问题列出来，以便不用一轮轮回答、对话能往前走。
2. 作为使用者，我想在一张卡片里逐题选择或输入并一次提交，以便不打断思路。
3. 作为使用者，我想一眼看到模型推荐的选项并直接采纳，以便少做判断。
4. 作为使用者，我想取消整批问题后模型停止重问并继续工作，以便不被一个问题卡住。
5. 作为使用者，我想刷新页面后待答的多题卡片还在，以便误刷新不丢答案。
6. 作为审批者，我想越界访问审批仍是单题、三档、不能自由输入，以便权限判断不被批量提问稀释。

## 实现决策

### 工具契约

- `questions` 必填，1..N 题；每题含非空 `question`、必填布尔 `allow_input`、可选的 `options`。`options` 只能在 `allow_input=true` 时省略或为空，否则 `INVALID_PARAM`；选项为非空字符串，按首次出现去重。
- 成功结果是 JSON 文本，`data.answers` 同构：

```json
{"answers":[{"question":"选哪个方案？","answer":"方案 B (Recommended)"}]}
```

  每题一项、顺序与 `questions` 一致；`answer` 是原始选项标签（保留推荐后缀）或去首尾空白的自定义文本。题面重复时按顺序对应。
- 有选项的题，第一项必须是模型推荐项且标签以 `(Recommended)` 结尾。这是提示词约束：工具不校验；页面只认后缀，不按位置兜底。
- 取消返回工具错误 `USER_CANCELLED`，不计入熔断失败。模型可见文本为：`the user cancelled this AskUser call and does not want this question asked again in this run. Continue with a sensible default or explain what you need.`
- 工具名保持 `AskUser`；不做逐题跳过，也不支持部分提交。

### 提示词

工具 description：

> Ask the user one or more concise questions when you need confirmation, a choice, or missing information before proceeding. Put every open question into one call instead of asking them one by one. If a question offers options, the first option must be your recommendation and its label must end with "(Recommended)". The result contains one answer per question, in the same order. If the user cancels, the call fails; do not ask the same question again in this run — continue with a sensible default or explain what you need.

系统提示词对应段落：

> Asking the user - AskUser: when you need the user to choose between concrete options, or to supply a short value you cannot infer, call AskUser instead of asking in prose. Gather every open question into one call; do not ask them one by one. If a question offers options, put your recommended option first and append "(Recommended)" to its label. Do not use AskUser to confirm routine steps. If the user cancels, continue with a sensible default or explain what you need, and do not ask the same question again in this run.

参数描述同步写明：`questions` 一次装下所有开放问题；`options` 第一项为推荐项并带后缀，仅在 `allow_input=true` 时可空；`allow_input` 表示允许自由输入。

### 页面

- 一次 `AskUser` 调用只产生一张 `choice` 卡片，`questions` 全部展开；模型发起标「需要你的选择」，审批发起标「权限审批」。
- 每题显示题面、选项按钮，`allow_input=true` 时另有输入框。点选项只改选中态；自定义文本与该题选中项互斥。所有题都有选中项或非空输入后「提交」才可用。
- 模型来源的题，只有带 `(Recommended)` 后缀的第一项显示「推荐」徽标并默认选中；不带后缀就不标记、不预选。审批选项没有后缀，因此没有推荐标记。
- 底部「取消」作废整批。已答卡片逐题显示“问题 → 回答”，取消后显示「已取消」。

### 事件与接口

- `choice` 事件字段：`source`、`questions`、`step`、`done`、`answers`、`cancelled`。待答时 `answers` 为空、`cancelled=false`；已答时 `answers` 逐题、`cancelled=false`；取消时 `answers` 为空、`cancelled=true`。
- `POST /api/choice` 只接受 `{id, action:"submit", answers:[{index, answer}]}` 或 `{id, action:"cancel"}`；`index` 从 0 开始且必须覆盖全部题。旧 `select` / `input` 动作移除；未知或已结束 id 返回 409，非法答案或漏题返回 400。
- 待答卡片刷新或 SSE 重连后仍可答；事件随会话保存，回看历史显示已答卡片。旧 `choice` 事件不兼容，不做迁移。

### 审批

越界访问审批仍只发一题：题面含工具名、读/写、目标路径、永久批准目录与当前模式，选项固定「仅本次 / 永久允许 / 拒绝」，`allow_input=false`。审批直接调用 `AskUser`，读取 `data.answers[0].answer`；三档映射不变，取消、未知值或异常仍按拒绝处理。审批也走“先选后提交”。

## 测试决策

- Seam A（进程内工具与审批契约）：批量提问成功时模型拿到与问题一一对应的答案；取消后模型收到工具错误，且不会因取消耗尽工具可用性；纯输入题无需选项；审批仍是单题三档、不能自由输入，取消按拒绝。
- Seam B（HTTP + SSE 会话契约）：用户一次待答能看到并提交多题；提交后卡片逐题显示答案且运行继续；取消后卡片标记取消、本轮继续；刷新/重连后仍可答；漏题、非法答案、过期 id 被拒；审批复用同一接口。
- 不测：前端 DOM、样式与预选交互（手工验收）；真实 LLM 是否遵守提示词；旧事件兼容。

## 不在范围

- 逐题跳过、部分提交。
- 多选、题面标题/详情、选项描述与图标。
- 批量审批或按问题/按工具的细粒度审批。
- 前端 DOM 自动化、移动端与窄屏适配。
- 旧 `choice` 事件与会话迁移。

## 补充说明

- 已知限制：推荐后缀不校验，模型不写后缀时页面不标记、不预选；取消后是否真的不再重问只靠提示词，没有运行时硬限制；页面断开后运行仍会一直等待，沿用旧限制。
- 术语见 [GLOSSARY.md](../../../../GLOSSARY.md)；审批取舍见 [ADR 0007](../../../adr/0007-web-approval-via-selection-tool.md)。
