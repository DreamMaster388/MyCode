# MyCode

MyCode 是一个运行在本地浏览器中的编码智能体（Coding Agent）。它会读取仓库、定位问题、修改文件、运行测试，并根据测试结果继续下一轮，而不是只给出一段修改建议。

项目基于开源框架 **HelloAgents** 二次开发。框架提供了 LLM 客户端、Agent 基类、上下文与工具注册等基础设施；本项目在此基础上重点补齐了四件事：

- 一个可落地的多步编码智能体主循环；
- 专用工具优先、Bash 兜底的工具体系；
- 应用层路径策略 + 内核围栏的双层安全边界；
- 可复现的 SWE-bench 风格评测闭环。

---

## 目录

- [评测结果](#评测结果)
- [核心设计](#核心设计)
  - [1. 基础编码智能体架构](#1-基础编码智能体架构)
  - [2. 双层安全模型](#2-双层安全模型)
  - [3. 上下文管理体系](#3-上下文管理体系)
  - [4. 评测系统](#4-评测系统)
- [快速开始](#快速开始)
- [使用方式](#使用方式)
- [项目结构](#项目结构)
- [测试](#测试)
- [环境变量](#环境变量)
- [框架与本项目的边界](#框架与本项目的边界)
- [来源与许可](#来源与许可)

---

## 评测结果

在 SWE-bench Lite 300 实例上，用 `deepseek-v4-flash`、禁网容器（`max_steps=50`、`workers=3`、`path_guard=True`）完成了一轮 2×2 消融：上下文治理开/关 × 六工具/仅 Bash。

| 配置 | 上下文治理 | 工具集 | resolved | 非空补丁 | 总费用 |
| --- | --- | --- | ---: | ---: | ---: |
| `full` | 开 | Read/Write/Edit/Grep/Glob + Bash | 193 / 300（64.3%） | 268 | 54.27 元 |
| `naive` | 关 | Read/Write/Edit/Grep/Glob + Bash | 205 / 300（68.3%） | 280 | 65.50 元 |
| `bash-only` | 开 | 仅 Bash | 201 / 300（67.0%） | 266 | 51.68 元 |
| `bash-only-naive` | 关 | 仅 Bash | 208 / 300（69.3%） | 290 | 63.82 元 |

- 单次 300 例内，四组相差不超过 15 例，未达统计显著；本轮实际生效的裁剪 + 召回主要收益是成本（token 降低 27%–31%、费用降低 17%–19%），代价是平均步数增加、空补丁增多，净解决率略降。
- 专用工具没有带来解决率提升，仅 Bash 反而略高；保留专用工具的理由是路径鉴权、可审计和更低的工具错误率，而不是分数。
- 固定 50 步上限是明显瓶颈：96 个空补丁中有 95 个发生在步数耗尽时。本轮摘要模块未触发，实际只验证了裁剪 + 召回；安全轴尚未做 300 例消融。

详细数据、实例级配对与失败分析见 [`docs/eval/swebench-lite-300.md`](docs/eval/swebench-lite-300.md)。

---

## 核心设计

### 1. 基础编码智能体架构

编码任务不是一次对话，而是一个不断收敛的循环：读代码、做判断、调用工具、观察结果，再决定下一步。

**主循环**

`CodeAgent` 基于 Function Calling 实现多步循环：

1. 把系统提示词、历史上下文和工具 Schema 发给模型；
2. 模型返回正文与工具调用；
3. 顺序串行执行工具，把结果写回历史；
4. 没有新的工具调用时自然结束；否则进入下一轮。

循环支持最大步数与 token 预算约束。触发上限时，会强制模型收起工具调用并输出纯文本结论，避免任务无限运行，也避免最终只留下一个半成品。

**工具体系**

编码智能体需要两类能力：精确的文件操作，以及执行外部命令。

- 专用工具负责后者之外的大部分工作：`Read`、`Write`、`Edit`、`Grep`、`Glob`；
- `Bash` 负责构建、测试、安装依赖和环境检查；
- `AskUser` 在 web 对话里一次提出多个问题，让用户逐题选择、补充短文本或整批取消，只在 web 入口注册；
- 工具通过统一注册表暴露 Schema，模型按 Function Calling 协议调用；
- 系统提示词要求“优先专用工具、仅在必要时使用 Bash”，减少用 `cat`/`sed` 模拟文件操作带来的不可控性。

工具结果全文写回历史，供审计与后续召回；发送前由 pruner 按字符阈值对所有工具消息统一做视图级中间裁剪（保留头尾、中间替换为指路 marker），不再落盘，避免模型只看到预览、排查依赖额外文件。

**页面入口**

模式切换和权限路径都在页面上完成：

- 输入框左下角的模式按钮切换 `plan` / `build` / `trusted`；
- 右侧权限面板查看和增删工作区外的读、写目录；
- 模型需要用户拍板或越界读/写时，对话区出现内联选择卡片，可逐题点选项、输入短文本或整批取消；有选项的题第一项是模型推荐项，标「推荐」并默认选中；权限审批复用同一张卡片；
- 输入框里的 `/mode`、`/allow` 等 `/` 开头文本不再改变状态，只按未知命令提示，不会进入模型。

因此模式切换、权限调整不消耗模型调用；审批直接调用选择工具，也不额外调用模型。

```text
用户输入
   │
   ├── /xxx 等命令 ── 本地提示未知命令
   │
   └── 普通任务
          │
          ▼
   LLM（流式 Function Calling）
          │
          ├── 无工具调用 ── 输出最终结论
          │
          └── 有工具调用
                  │
                  ▼
          工具执行 + 结果写回
                  │
                  ▼
          写回历史，进入下一轮
```

### 2. 双层安全模型

编码智能体和聊天机器人最大的区别是：它会真的执行命令、真的改文件。安全边界不能只靠提示词。

MyCode 把安全拆成两层：**应用层决定“能不能做”**，**内核层保证“只能做到这里”**。

#### 第一层：模式、路径策略与审批

三种运行模式覆盖不同的工作场景：

| 模式 | 专用工具可读 | 可写 | 越界访问 |
| --- | --- | --- | --- |
| `plan` | 项目目录 + 权限路径 | 无 | 外部读需审批；写拒绝 |
| `build` | 项目目录 + 权限路径 | 项目目录 + 权限路径 | 外部读/写需审批 |
| `trusted` | 全盘 | 项目目录 + 权限路径 | 读全盘；越界写拒绝 |

- `plan` 用于只读探索和方案设计，从策略上就不可能修改文件；
- `build` 是日常编码模式，项目目录内直接读写；项目外读/写会在对话里请求审批，也可以先在右侧权限面板添加路径；
- `trusted` 放开全盘读取，但仍限制写入范围，避免“信任模式”变成“全盘可写”。

web 模式下模型越界读/写会在对话里弹出「权限审批」卡片：用户可选「仅本次」「永久允许」或「拒绝」，永久允许把对应目录加入当前会话的权限路径；审批直接调用 `AskUser` 的选择卡片（始终单题、先选后提交），不经过模型，也不允许自由输入，选择结果最终作为触发工具的结果回到页面。`plan` 的写和 `trusted` 的越界写仍在策略层直接拒绝，不弹卡。审批等待页面回答，页面断开时本轮会一直等待，直到重连或取消。用户也可以继续通过右侧权限面板手动添加读、写目录；权限路径按会话保存在当前进程内存中，不跨进程持久化。

#### 第二层：Bash 的内核围栏

Bash 不进入逐次审批，因为每次执行都弹窗会失去交互价值；但它始终运行在内核围栏内：

- Linux 下优先使用 **Landlock**，同时限制读和写；
- Landlock 不可用时降级到 **bwrap**，仍然提供写围栏；
- 两者都不可用时直接拒绝执行，绝不退回无围栏运行；
- 系统读根按“命令能启动”的最小集合收敛，不再整目录放开 `/etc`、`/proc`、`/sys`；
- 写范围限定在项目目录、用户批准目录和必要的临时目录。

内核规则在 `exec` 之后继续生效，因此 `env`、`sh -c`、`xargs`、管道和重定向都无法绕过。应用层负责策略与审批体验，内核层负责最终边界，两者职责不重叠。

### 3. 上下文管理体系

编码任务往往持续几十轮，上下文管理直接决定 Agent 能否稳定工作。当前上下文体系由 history（原始记录与摘要）、builder（组装）和三个上下文治理模块（截断、摘要、历史召回）组成；截断与摘要由 builder 编排，历史召回以 `Recall` 工具形式提供，开关打开时注册给模型。

- **历史只追加**：消息按顺序追加并分配稳定 id，不原地修改，便于回放、序列化和缓存；
- **Token 计量**：builder 以最近一次主循环成功请求的真实 `prompt_tokens` 与该次实际发送视图的最大消息 id 为锚点（`clear`/`load` 后清空），仅对锚点之后在实际视图（裁剪、摘要遮蔽后）中新增的消息及本次 `extra_messages` 按实际发送 payload JSON 做字符数（`ceil(字符数 / 4)`）和 UTF-8 字节数（`ceil(字节数 / 4)`）双估算，不引入 tokenizer；
- **上下文治理模块**：截断、摘要、历史召回分别由三个开关控制，默认全关；前两者在 builder 中生效，召回在开关打开时注册 `Recall` 工具给模型。三开关全关时，直接发送历史并丢弃 summary 消息，不做溢出检查；
- **摘要**：开启后按双阈值触发（`锚点 + 字符估算 > context_window × compression_threshold` 或 `锚点 + UTF-8 字节估算 > context_window`）；先在裁剪视图上按摘要的 `replace` 遮蔽消息并把摘要前插，再按可见 assistant 轮数 `A` 切分选区——`A < 2` 时跳过摘要并原样返回视图；`A ≥ 2` 时保留 `keep = min(context_summary_keep_rounds, A - 1)` 轮（默认 `context_summary_keep_rounds=10`），严格从倒数第 `keep` 条 assistant 开始划分保留区（不回退到 user），`A ≤ 配置值` 或保留区自身仍超阈值时按每次 build 逐轮让出最旧 1 轮，把边界之前的非空压缩区（有旧摘要时连同旧摘要）交给主 LLM 生成结构化摘要——无旧摘要走普通摘要，有旧摘要走增量摘要。摘要使用中文八个小节（当前任务 / 项目背景 / 已完成工作 / 当前实现状态 / 技术决策 / 问题与风险 / 待办事项 / 用户偏好与约束），关键点用 `[id=N]` 标注来源；输入按选区原样渲染，不额外裁剪；模型异常或返回空时降级为只保留 role/id 的占位摘要。`replace` 记录本次直接遮蔽的消息 id 完整列表。摘要调用的 usage 计入本次 run 的输入/输出/缓存/总 tokens 与 `max_run_tokens` 预算；`total_steps` 与评测请求次数不变。已知限制：`A = 1` 且仍超阈值时跳过摘要，可能超窗；裁剪/摘要缩小锚点范围内旧消息时，到下一次真实 usage 前会短暂高估；无锚点时 `system`/tool schema 未计入估算；字符阈值对中文仍偏低，依赖字节硬阈值兜底；增量降级会保留旧摘要并累积 role/id 行；输入超窗失败即降级；不校验输出格式与引用；
- **工具输出**：工具结果全文进入历史、不落盘；发送前由 pruner 对所有超长工具输出统一保留头尾、中间替换为 marker，且只在结果更短时替换，history 原文不变；单条消息的裁剪形态只取决于自身内容与历史下标，会话增长时已发送前缀保持稳定，以提升缓存命中率；
- **可观测性**：每轮模型输出、工具调用与结果，以及摘要调用（模式、降级、usage、耗时、内容）写入 trace，便于复盘失败路径和摘要成本。

这套机制的目标不是“塞进更多内容”，而是在有限预算内保留最有用的信息。

### 4. 评测系统

只看模型输出很难判断一个编码 Agent 是否真的完成了任务，因此项目提供两条评测路径。

**本地 SWE 风格 harness**

对每个实例：

1. 建立干净的 git 仓库；
2. 运行 Agent，让它修改代码；
3. 提取 `git diff` 作为模型补丁；
4. 应用 golden 测试；
5. 运行测试并解析结果；
6. 按 `FAIL_TO_PASS` 与 `PASS_TO_PASS` 判定是否解决。

只有原有失败用例全部转绿、且原有通过用例没有回归，实例才算 `RESOLVED`。结果以 JSONL 落盘，同时保留补丁、测试结果与步数/token/耗时等指标。

本地 harness 仅用于开发期快速迭代，不作为正式评测结果。

**真实 SWE-bench 容器执行**

`eval/run_predictions.py` 支持在 SWE-bench 实例容器内运行 Agent，并把工具操作通过容器执行：

- 默认关闭容器网络，强制 pip / HuggingFace 离线；
- 文件工具默认在容器内做路径校验（全盘可读，仅 `/testbed`、`/tmp`、`/dev/null` 可写）；做消融实验时可用 `--no-path-guard` 关闭；
- Agent 循环在宿主机，文件读写与命令执行进入实例容器；
- 产出官方格式的 `predictions.jsonl`，可交给 SWE-bench 官方 harness 判分；
- 同时输出每实例的诊断信息，便于定位“没改对”还是“没跑起来”；
- `eval/run_ablation.py` 按 YAML 单臂驱动上下文/工具/安全消融，自动完成生成、续跑与官方判分；本轮 2×2 结果即由四份配置生成。

---

## 快速开始

要求 Python 3.10+。安全围栏以 Linux 为目标平台；Bash 没有可用的沙箱后端时会 fail-closed，而不是无围栏执行。

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置模型
cp .env.example .env
# 编辑 .env，至少填入 LLM_API_KEY

# 3. 启动
python main.py
# 或
python -m agents
```

启动后按终端打印的地址在浏览器打开（经 SSH 使用时走隧道）；服务关闭前浏览器是唯一交互入口。

---

## 使用方式

`python main.py` 启动服务后，在浏览器打开终端打印的地址（或 SSH 隧道地址）。选择工作区后：

- 输入框左下角的模式按钮切换 `plan` / `build` / `trusted`；
- 右侧权限面板查看、添加、删除工作区外的读、写目录；
- 模型需要拍板或越界访问时，对话区出现选择卡片；逐题选择或输入后一次提交，或整批取消；
- 消息、思考、正文与工具调用在对话区流式显示；
- 输入 `/技能名 请求` 调用启动目录 `.agents/skills` 下的技能；请求可为空或跨多行，技能正文会拼在请求前交给模型，页面与会话标题仍显示原文；
- 其余 `/xxx` 仍只显示未知命令，不进入对话；输入 `/` 不弹补全菜单；
- 技能目录不自动授权读取，模型读取其中的 `scripts/`、`references/` 时走现有权限审批。

技能放在启动目录的 `.agents/skills/<目录>/SKILL.md`，frontmatter 至少要有 `name` 与 `description`，命令名取 `name`。名字区分大小写，只识别消息首段；每次调用前重扫目录，新增或修改 `SKILL.md` 后下一条命令即生效。同名技能按目录名排序取第一个，坏文件会被跳过。

`/mode`、`/allow` 已移除；模式与权限路径按会话保存在当前进程内存中，重启回默认。

---

## 项目结构

```text
MyCode/
├── main.py                 # Web 入口：启动服务，浏览器是唯一交互入口
├── agents/
│   ├── agent/              # CodeAgent 主循环与框架内置 Agent
│   ├── web/                # 页面、会话、SSE、AskUser 与 web 审批
│   ├── tools/              # 工具注册、专用工具、Bash、路径授权
│   ├── fs/                 # 路径身份与读写策略
│   ├── sandbox/            # Landlock / bwrap 内核围栏
│   ├── context/            # 历史存储、builder、裁剪/摘要模块
│   ├── cli/                # 输入框命令识别与未知命令提示
│   ├── core/               # LLM 客户端、流式协议、配置、生命周期
│   ├── observability/      # trace 记录
│   └── skill/              # 技能加载
├── eval/                   # 本地 harness 与 SWE-bench 容器执行
├── test/                   # pytest 单元与集成测试
└── requirements.txt
```

---

## 测试

```bash
python -m pytest test/
```

当前测试覆盖：

- 模式切换、策略判定与审批决策；
- AskUser 多题选择卡片与 web 页面审批；
- 文件工具的读写鉴权与一次性/永久批准；
- Landlock 启动器、读写围栏、后端选择；
- Bash 在围栏内的执行与拒绝识别；
- Web 模式/权限契约、历史管理与补丁提取；
- 技能命令的命中、注入、热更新与坏技能容错。

沙箱相关集成用例需要 Linux Landlock 支持。

---

## 环境变量

复制 `.env.example` 为 `.env` 后填写：

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `LLM_MODEL_ID` | 是 | 模型 ID，如 `deepseek-chat` |
| `LLM_API_KEY` | 是 | 模型 API Key |
| `LLM_BASE_URL` | 是 | 兼容 OpenAI 格式的服务地址 |
| `LLM_TIMEOUT` | 否 | 请求超时（秒），默认 60 |

兼容 DeepSeek、Qwen、Kimi、智谱、Ollama 等 OpenAI 格式接口。

---

## 框架与本项目的边界

本项目以 `40d5ba6 "引入框架"` 为分界：该提交带入的代码属于 HelloAgents 原生能力；此后新增的代码，以及对框架文件的修改，均为本项目自研。

### 框架原生

| 模块 | 内容 |
| --- | --- |
| `agents/agent/` | `SimpleAgent`、`ReActAgent`、`ReflectionAgent`、`PlanSolveAgent` 四种 Agent 实现 |
| `agents/core/` | `exceptions.py`、`lifecycle.py`、`llm_error.py`、`session_store.py`、`streaming.py` 等基础协议与运行时 |
| `agents/observability/` | `trace_logger.py`，JSONL / HTML trace 记录 |
| `agents/skill/` | `loader.py`，技能加载（供技能命令使用） |
| `agents/tools/` | `circuit_breaker.py`、`errors.py`、`response.py` 等工具基础设施 |
| `agents/tools/builtin/` | `calculator.py`、`devlog_tool.py`、`task_tool.py`、`todowrite_tool.py` 等通用工具 |
| 工程基础 | `.env.example`、原始依赖声明等 |

### 本项目完全自研

| 模块 | 内容 |
| --- | --- |
| `agents/agent/code_agent.py` | 编码智能体主循环：Function Calling、流式事件、工具执行、步数与 Token 预算、收尾兜底、摘要 usage 记账与 trace |
| `agents/core/mode.py` | `AgentMode`（plan / build / trusted）与 `ModeGuard`：模式到策略的映射、批准目录、审批入口 |
| `agents/core/approval.py` | 审批请求与决策模型、控制台审批器、无交互默认拒绝 |
| `agents/web/` | 页面、会话与 SSE、AskUser 多题选择卡片、web 审批适配 |
| `agents/fs/` | 路径身份解析、读写策略、可读/可写根、`read_all` |
| `agents/sandbox/` | Landlock / bwrap 后端、Landlock 启动器、后端选择与通用 `argv` 包装 |
| `agents/cli/` | 输入框命令识别与未知命令提示 |
| `agents/tools/builtin/` 新增 | `bash_tool.py`、`grep_tool.py`、`glob_tool.py`、`fs_access.py` |
| `eval/` | SWE-bench 风格 harness、Docker 实例沙箱、容器版工具、预测生成、补丁提取与判定 |
| `test/` | 模式、策略、审批、工具、沙箱、Web 契约、上下文与评测相关测试 |
| 文档 | `README.md` |

### 在框架文件上的改造

| 文件 | 改动内容 |
| --- | --- |
| `agents/core/agent.py` | 接入 `ModeGuard`；接入 `HistoryManager` 与 `ContextBuilder`；移除工具输出截断组件与技能工具自动注册 |
| `agents/core/config.py` | 三个上下文治理模块开关、窗口/阈值、裁剪参数与摘要保留轮数配置；删除旧摘要/截断配置与技能开关 |
| `agents/core/message.py` | 增加历史 id、`tool_call_id`、`tool_calls`、摘要 `replace` 完整 id 列表，以及 LLM 字典互转 |
| `agents/context/history.py` | 重构为只追加历史存储；token 计量迁到 builder，摘要/上下文组装迁出 |
| `agents/context/builder.py` | 重写为 `ContextBuilder`：上下文组装、token 计量、截断与摘要编排；召回改由 `Recall` 工具承担 |
| `agents/context/pruner.py` | 裁剪模块：对所有工具消息统一做中间裁剪，不改写 history |
| `agents/context/summary.py` | 摘要模块：遮蔽、选区、普通/增量摘要 prompt、主 LLM 调用与降级 |
| `agents/context/truncator.py` | 删除；工具结果全文进入历史 |
| `agents/context/token_counter.py` | 删除；Token 计量职责已迁入 `ContextBuilder` |
| `agents/core/llm.py` | 新增带工具调用的流式接口 |
| `agents/core/llm_adapters.py` | OpenAI 适配器支持流式工具调用、思考过程与用量统计 |
| `agents/core/llm_response.py` | 新增流式 chunk 类型、工具调用结构、`reasoning_content` |
| `agents/tools/base.py` | 新增 `access_kind` / `path_params` 能力元数据与 `brief()` 结果摘要 |
| `agents/tools/registry.py` | 工具名大小写不敏感索引、查找、注销与熔断器键归一 |
| `agents/tools/tool_filter.py` | 只读/全量/自定义过滤器改为大小写不敏感，移除技能工具白名单 |
| `agents/tools/builtin/__init__.py` | 导出 `BashTool`、`GrepTool`、`GlobTool`、`RecallTool`，移除 `SkillTool` 导出 |
| `agents/tools/builtin/recall_tool.py` | 历史召回工具：按 `HistoryManager` 下标取回原文或内容切片，不接入沙箱与 `ModeGuard` |
| `agents/tools/builtin/file_tools.py` | Read/Write/Edit 接入路径身份、读写鉴权与审批；写入为直接覆盖 + 路径串行化，保 BOM 与换行风格 |
| `agents/skill/loader.py` | 改为技能命令加载器：按 frontmatter `name` 扫描、按需读取正文、每次调用重扫，处理同名与坏文件 |
| `agents/tools/builtin/skill_tool.py` | 删除；技能改由斜杠命令注入 |
| `main.py` | 从 `SimpleAgent` 改为 `CodeAgent` 流式入口；注册命令、模式守卫与工具策略 |
| `requirements.txt` | 调整依赖下限，移除 `tiktoken`，补充 `PyYAML`，测试/评测依赖标注为可选 |
| `.gitignore` | 增加运行日志、评测产物、`.opencode/`、临时文件等忽略项 |

---

## 来源与许可

### 框架来源

本项目以开源项目 **HelloAgents** 为底座，框架与本项目的具体边界见上一节。

- HelloAgents：https://github.com/jjyaoao/HelloAgents
- 引入提交：`40d5ba6 "引入框架"`

### 许可证

本项目是 HelloAgents 的衍生作品，遵循 **CC BY-NC-SA 4.0**（署名—非商业性使用—相同方式共享 4.0 国际）许可证，完整条款见仓库根目录 [LICENSE](LICENSE)。

- 需注明原作者；
- 修改后的作品须使用相同许可证；
- 不得用于商业目的；商业使用请联系原作者获取授权。
