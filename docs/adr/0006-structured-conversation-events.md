# 0006 页面改为结构化事件流

- 状态：已接受（2026-12-02）

本轮把浏览器对话区从「服务端捕获 stdout 得到的一条纯文本流水」改成「agent 产出、服务端保存并推送的结构化事件流」：`CodeAgent.stream_run` 在原有思考/正文事件之外新增工具调用与结果、运行级错误、命令输出等事件，Web 只消费事件，不再把 stdout/stderr 当对话内容；启动横幅之后整个进程的 stdout/stderr 丢弃，终端保持静默。会话文件里的 `transcript` 文本替换为事件数组（含工具参数与结果全文），每轮结束落盘；旧格式会话不做迁移，直接标为不可打开。页面按事件渲染成按步骤分组的时间线：思考默认折叠，工具卡片只显示工具名与关键参数、不显示成功/失败与耗时，正文流式时按纯文本、完成后用本地随附的 marked + highlight.js + DOMPurify 渲染并清洗 Markdown，主题固定深色。这样取舍是用「前端不再是单文件、页面事件流与原始记录各存一份全文、旧会话不可读、展示层与 agent 事件协议绑定」换「思考、正文、工具与命令可以分别渲染、折叠与回看，且不再把调试打印倒进对话」。这个决定难以回退：事件结构会随会话持久化，前端、SSE、存储与 agent 事件协议同时依赖它；若退回纯文本，需要改回捕获 stdout、重写存储格式并丢弃现有事件。本决定取代 [0004](0004-web-ui-as-only-entry.md) 中「单文件前端、纯文本输出」与 [0005](0005-workspace-sessions-and-persistence.md) 中「页面流水为文本」的部分。

思考模型判定同时从模型名关键字白名单（`reasoner`/`o1`/`o3`/`thinking`）改为能力探测：流式与非流式响应里出现 `reasoning_content` 即视为思考。`deepseek-v4-flash` 不在旧名单里，推理内容曾被整段丢弃。

为保住 SWE-bench 评测的可比性，`_execute_tool_call` 保持 `-> str` 的返回契约不变，`eval/container_runner.py` 的 `InstrumentedCodeAgent` 覆盖继续生效；评测发出的 messages、tools 与写回历史的工具结果逐字不变，本次改动只影响展示与存储层。
