# 评审：安全模型重构（先删后建）

对照：`docs/sdlc/refactor/security-module/spec.md`、同目录 `issues/01–10`、`0dbc696..HEAD` 的 diff（2 个提交，94 个文件，+1683/−5217）。

## 结论

**有条件通过**：一份状态、一份策略、一处判定的主结构已经落地，plan/build/trusted、审批、面板、两个开关和 eval 边界都跑通；但重启后的历史会话会把 `security.mode: plan` 静默降回 build（安全语义被削弱），审批卡片也丢了「权限审批」标识，两处需在合并前修掉。其余是 fail-open 回退、状态推送、文档与测试缺口，不阻塞。

## 必须修（阻塞）

- [ ] [bug] 重启后打开历史会话时 preset 固定为 build，`security.mode` 被忽略 — `agents/web/session.py:245`（`_record_from_meta` 用 `SessionRecord.security` 的默认值，见 `:77`；新会话在 `:311`/`:411` 走配置）。影响：配置 `security.mode: plan` 时，新会话只读，但重启后打开历史会话得到 build，工作区写从拒绝变为放行。怎么改：让 `_record_from_meta` 成为实例方法并用 `SecurityState(self.config.security.mode)` 初始化，补一条「plan 配置 + 落盘会话 + 重启 + open_session」测试。
- [ ] [需求] 审批卡片不再显示「权限审批」，也没有审批样式 — `agents/web/static/index.html:545`（`wrap.className` 恒为 `event choice`，`:551` 恒为「需要你的选择」；`grep approval` 无 CSS）。影响：越界审批与模型发起的 AskUser 在页面上不可区分，违反 GLOSSARY「权限审批发起的卡片标「权限审批」并展示路径信息」与 ticket 08「弹出单题卡片」。怎么改：恢复 `event.source === 'approval'` 的 class 与 label，并补回 `.event.choice.approval` 明暗两套样式；用真实 `WebSession` 走一遍审批卡片测试。

## 建议修（不阻塞）

- [ ] [bug] 审批选「永久允许」后 grant 已生效，但右侧面板要等本轮结束才更新 — `agents/web/approval.py:50`；`answer_choice`（`agents/web/session.py:695`）只更新 choice 事件，不推进 `state_version`。影响：长任务中用户看不到刚授权的目录。怎么改：给 `WebApprovalHandler` 注入 `WebSession._bump_state` 回调，或在该次 `answer_choice` 成功后补一次状态推送。
- [ ] [bug] `rg` 不存在回退到 `grep` 时，同一次 Grep 会对同一路径再判定一次 — `agents/tools/builtin/grep_tool.py:101`；`run` 已在 `:51` 判定，`_fallback_to_grep` 在 `:102` 又调 `_check_access`。影响：用户选「仅本次」后回退路径会再弹一次审批。怎么改：删掉 fallback 里的 `_resolve`/`_check_access`，复用 `run` 已通过的判定。
- [ ] [质量] `path_guard=false` 时工厂伪造了一个 `read_all=True`、`write_roots=("/",)` 的 `AccessPolicy`，而不是「不接策略」 — `agents/web/agent_factory.py:38`。影响：行为虽等价（全放行、不审批），但在 `SecurityState` 之外多出第二个策略来源，违背「一份策略」；后续改判定要同步改这里。怎么改：关守卫时传 `policy_provider=None` 并让 `PathTool` 跳过 `_check_access`（或显式旁路标志），删掉 `allow_all`。
- [ ] [bug] 取策略的异常回退是 fail-open — `agents/tools/builtin/fs_paths.py:44` 与 `agents/tools/builtin/bash_tool.py:49` 都 `except Exception: pass`，随后落到 `write_allowed=True` 的默认策略。影响：plan 会话里 provider 一旦抛错，`Write`/`Edit` 或 Bash 会放行工作区写入；生产 provider 当前不抛，但这是安全路径上的兜底。怎么改：异常时回退到 `write_allowed=False`、`approval_allowed=False`，或直接返回失败关闭的错误。
- [ ] [需求] README 仍写权限面板可以「增删」授权目录 — `README.md:85`；同文件 `:135` 已写「不再手动添加路径」。影响：读者会按文档找添加入口。怎么改：改成「查看和撤销工作区外的读、写授权目录」。
- [ ] [测试] 删除了 `test/web/test_17_approval_choice.py` 与 `test/web/test_18_approval_http.py` 后，没有等价替代 — `test/web/test_08_approval.py:40` 只直接拼 `ReadTool` + `FakeAsk`。影响：`AgentContext.approval` 没接到工具、或 `source="approval"` 没进 SSE/choice 事件时，541 条测试仍全绿；这次 UI 标识丢失正是没被覆盖到。怎么改：用 `ScriptedAgent` 在 `stream_run` 里调用真实 `ReadTool`，断言 SSE 出现 `source="approval"` 的单题卡片与三个选项，提交「永久允许」后断言工具 success、`/api/state` 的 `read_roots` 含该目录且第二次访问不再弹卡。
- [ ] [测试] 模式切换没有在切换后用同一工具实例实际读写 — `test/web/test_12_mode_switch.py:15`；判定矩阵也缺 plan 读界内、trusted 写界内、写穿软链、同前缀兄弟目录（`test/security/test_policy.py:30`、`:101`）。影响：工具若缓存旧 policy，切换只改快照，测试仍绿；`_within` 若退化成 `startswith`，`ws2` 会被误判。怎么改：用同一 `SecurityState` 构造一次工具，切 preset 后实际读写；参数化补满 3×2×4，并补 `ws`/`ws2` 同级前缀用例。
- [ ] [测试] Bash 用例的模块级 `skipif` 会连带跳过不依赖 Landlock 的 fail-closed 与开关用例 — `test/tools/test_bash_access.py:14`。影响：无 Landlock 的 CI 里，`kernel_sandbox=false` 不包装、无后端 fail-closed 两条最该保护的行为反而全跳过。怎么改：skipif 只放在真正需要读围栏的 trusted 用例；fail-closed/开关用例无条件运行（它们已 monkeypatch `available`）。
- [ ] [测试] 面板撤销只断言数组变化，没有用被撤销目录再访问 — `test/web/test_13_permissions.py:16`。影响：撤销只改快照而工具仍持旧 grant 时测试仍绿。怎么改：撤销后用该目录构造 `ReadTool(policy_provider=..., approval=FakeAsk(DENY_LABEL).request)` 访问，断言 ERROR 且审批再次被调用。

## 需求完成度

| 需求 | 结论 | 证据 |
| --- | --- | --- |
| 01 基线冒烟 | 已实现 | `test/smoke/test_entry_baseline.py:16`、`:61`；541 passed |
| 02 eval 去安全 | 已实现 | `eval/container_runner.py:92`、`:163`；`test/eval/test_worker_run_task.py:110` |
| 03 web 去安全入口 | 已实现（中间态，最终由 07/08 重建） | `agents/web/static/index.html` 已无旧模式/面板/审批代码；旧测试删除 |
| 04 工具去鉴权 | 已实现（中间态，最终由 07/09 重建） | `agents/tools/builtin/fs_access.py` 删除；`fs_paths.py`/`bash_tool.py` 重新接入 |
| 05 删除核心 + 沙箱裸根 | 已实现 | `agents/sandbox/base.py:35`、`:84`；`agents/security` 新包；旧 `agents/fs`/`mode`/`approval`/`security` 删除 |
| 06 新策略核心 | 已实现（软链写方向无专门用例） | `agents/security/state.py:9`、`policy.py:55`；`test/security/test_policy.py` |
| 07 web 模式与文件工具 | 做了一半 | `session.py:311`、`fs_paths.py:52`；历史会话重启后走 build，见阻塞项 1 |
| 08 审批与权限面板 | 做了一半 | `approval.py:21`、`session.py:445`、`index.html:929`；卡片标识丢失、grant 写入不推 state、web seam 测试缺失 |
| 09 Bash 与两个开关 | 已实现（`path_guard=false` 实现方式偏离） | `agent_factory.py:45`、`:60`；`bash_tool.py:83`；`test/tools/test_bash_access.py` |
| 10 文档与验收 | 做了一半 | `README.md:112`、`GLOSSARY.md:131`、`ADR 0010`；README `:85` 仍写「增删」 |

## 已核对，不成立

- `delete_session` 删除失败时新 agent 未 finalize：基线代码同样在 `store.delete` 前构造 agent，属既有问题，未计入本分支。
- Bash 没有直接调用 `decide`：它消费同一 `AccessPolicy` 的读写根，内核后端本来只接受根、不做 allow/ask/deny；规格「Bash 根适配都消费 decide」是字面表述，实际以同一策略为准。这一点可在 spec 里改成「同一策略」以免误读。
- `test/smoke` 只覆盖首页与 fake worker：这是它作为「稳定冒烟」的设计，装配细节由 `test_worker_arms`/`test_21`/`test_09` 承接。
- 全量测试在默认 shell 下会因 `$HOME` 写入受限而失败：这是 DSH `workspace-write` 与 shell 落回 base 的环境问题；用 agent_env + 工作区临时 HOME 后 541 passed，不是本分支回归。

## 多余改动（不阻塞）

- `agents/tools/builtin/file_tools.py:215`、`:224`、`:250-257` 的 `except Exception`、`entry→item`、`_format_size` 浮点化，以及 `agents/core/agent.py` 的 `TraceLogger` 导入清理，都是评审阶段 mypy 顺手改动，与安全重构无关；可保留，也可拆出。

## 怎么验证

```bash
TMPHOME=$(mktemp -d "$PWD/.tmp-home.XXXXXX")
PATH="/home/lyd/anaconda3/envs/agent_env/bin:$PATH" HOME="$TMPHOME" \
  /home/lyd/anaconda3/envs/agent_env/bin/python -m pytest test/ -q
rm -rf "$TMPHOME"
```

- 复现历史会话模式：按 `agents/web/session.py:245` 构造一条落盘会话，用 `Config(security={"mode": "plan"})` 新建 `WebSession` 后 `open_session`，当前 `/api/state` 的 `mode` 会是 `build`。
- 审批卡片：越界 `Read` 触发审批，检查页面卡片标题应为「权限审批」而非「需要你的选择」。
- 开关：在 `path_guard=false` 与 `kernel_sandbox=false` 下分别执行一次越界 `Read` 与 Bash 写，确认只放开对应层。

## 未覆盖

- 真实 docker/镜像、真实 LLM、浏览器 DOM；只验证了 TestClient 与 fake sandbox。
- Landlock 与 bwrap 的真实降级切换未在无 Landlock 机器上复跑。
- `SecurityState` 的 grant 写与 `/api/state` 快照并发：`snapshot` 在 `session.py:188` 迭代 set，审批在 `approval.py:50` 无锁写入，理论上存在 `Set changed size during iteration` 窗口；未构造竞态，待人工确认是否需要在 `SecurityState` 内加锁。
- `delete_session` 失败路径的 agent 收尾是既有问题，未深入。
