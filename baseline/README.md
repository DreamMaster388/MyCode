# 行为基线

这套测试为后续大范围重构固定模型可见行为：删类、改接口、调整目录、重写实现后，
只要发给模型的请求 body 与调用顺序不变，基线就通过。完整决策背景见
[`docs/adr/0012-behavior-baseline-contract.md`](../docs/adr/0012-behavior-baseline-contract.md)。

## 契约

- 入口是仅测试使用的命令行：`python -m baseline run <scenario>` 与
  `python -m baseline record <scenario>...`。入口内部 import 哪些类、如何装配可以随重构改写，
  命令行、场景格式与黄金记录保持稳定。
- 契约只包括发往模型服务的 JSON body 与调用顺序。method、路径、header 不参与比较。
- 比较对象包含主循环调用和摘要等所有模型调用。
- 黄金记录在测试中不会被改写；只有显式 `record` 并人工审阅 diff 后才更新。
- 不覆盖：worker 协议、容器、内核沙箱、文件系统与命令的静默副作用、运行事件、trace、退出码，
  以及不产生后续模型请求的失败路径。只覆盖 OpenAI 兼容协议。

## 目录

```text
baseline/
├── __main__.py        # python -m baseline
├── cli.py             # run / record
├── scenario.py        # 基线自有的场景格式与校验
├── fake_model.py      # 本地 OpenAI 兼容假模型（固定回复）
├── agent_runner.py    # 夹具、子进程与父进程侧编排
├── _agent.py          # 被允许随重构改写的装配胶水
├── normalize.py       # 固定规则归一
├── scenarios/*.yaml   # 场景
└── goldens/*.json     # 冻结的规范化请求序列
```

## 命令

```bash
# 运行单个场景，向 stdout 输出规范化后的请求序列
python -m baseline run baseline/scenarios/agent_basic_read.yaml

# 显式重录一个或多个黄金记录，随后人工审阅 git diff
python -m baseline record baseline/scenarios/agent_basic_read.yaml

# 基线测试（CI 会随全量 pytest 一起运行）
python -m pytest test/baseline -q
```

录制流程：有意识地改变行为 → 运行 `record` → 检查 diff 中每个请求体 → 提交。
测试失败时不会自动更新黄金。

## 场景格式

路径一律相对场景根目录，不得是绝对路径或包含 `..`。临时目录里会创建 `workspace/`
作为工具的工作区；夹具可以放在根目录其他位置（例如 `outside/`）。

```yaml
task: 用户输入
files:                       # 可选；相对场景根目录的文本文件
  workspace/a.txt: "alpha\n"
links:                       # 可选；软链路径: 相对场景根目录的目标
  workspace/link: outside
agent:                       # 可选
  max_steps: 25
  max_run_tokens: 0
  prompt: null               # 省略或 null 时使用被测实现当前的默认提示词
llm:
  model: baseline-model      # 原样进入请求 body
  temperature: 0.0
  max_tokens: null
  responses:                 # 按调用顺序消费的固定回复
    - content: ""
      reasoning: 可选思考文本
      tool_calls:
        - id: call-1
          name: Read
          arguments: '{"path":"a.txt"}'   # 模型给出的原始 JSON 文本，原样进入历史
      usage:                 # 可选，原样作为 OpenAI usage 返回
        prompt_tokens: 10
        completion_tokens: 2
        total_tokens: 12
    - content: 最终回答
tools:                       # 可选；省略时为六个内置工具全部启用
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
context:                     # 可选；省略时三类上下文治理都关闭
  window: 128000
  compression_threshold: 0.8
  truncation:
    enabled: false
    threshold: 2000
    head_chars: 1500
    tail_chars: 500
  summary:
    enabled: false
    keep_rounds: 10
  recall:
    enabled: false
security:                    # 可选；默认 build + path_guard 开
  mode: build                # plan / build / trusted
  path_guard: true
  read_grants: []
  write_grants: []
  approvals: []              # 每次 ask 按顺序消费 allow / deny；用尽即拒绝
```

补充约定：

- 场景格式由基线自有，不是项目的 agent 配置；`_agent.py` 负责翻译成当前配置。
- 场景里的工具参数是模型在工具调用中实际给出的内容。要访问 `workspace/` 之外的夹具，
  从工作区用相对路径（如 `../outside/secret.txt`）。
- 假模型总是使用 `responses` 中的下一项，不根据请求内容匹配。脚本耗尽后返回 400，
  该请求仍会被记录，因此会体现为请求序列差异。
- `agent.prompt` 省略时会走当前默认提示词，所以默认提示词的变化也会被捕获。
- 内核沙箱固定关闭；Bash 是真实执行的子进程，运行在临时 `workspace/` 中，环境固定
  `TZ=UTC`、`LC_ALL=C.UTF-8`、`PYTHONHASHSEED=0`、`PYTHONDONTWRITEBYTECODE=1`。
- 审批决策由场景注入，审批交互本身不进入黄金；只观察它如何改变后续模型请求。

## 归一化

比较前只做全局固定规则替换，不做逐场景掩码：

- 临时工作区路径 → `<WORKSPACE>`，场景根目录其他路径 → `<ROOT>`；
- `YYYY-MM-DD HH:MM:SS` / ISO 时间戳 → `<DATETIME>`（例如 Read 列目录的修改时间）；
- UUID → `<UUID>`。

其余内容按结构化完整相等比较：对象键序、空白不计；数组顺序、字符串内容、字段有无全部严格比较。
场景夹具和命令应避开其余环境相关输出（主机名、用户、locale、随机数等）。

## 黄金记录

```json
{
  "requests": [
    { "messages": [], "model": "baseline-model", "stream": true, "tools": [] }
  ]
}
```

每个场景一条记录，按调用顺序列出发送给模型的 body。JSON 以 Unicode 和排序后的键输出，
便于审阅 diff；实际比较在解析后的结构上做。

## 新增场景

1. 在 `baseline/scenarios/` 添加 YAML，保持 `responses` 次数与预期模型调用次数一致。
2. 运行 `python -m baseline run <scenario>` 观察请求；确认场景确实触发了目标机制。
3. 运行 `record` 生成黄金，人工审阅其中的消息、工具 schema 与工具结果。
4. 运行 `python -m pytest test/baseline -q`。

当前场景按 agent runtime、上下文治理、安全策略与审批、工具集分成聚焦场景，
另加跨机制的端到端任务。
