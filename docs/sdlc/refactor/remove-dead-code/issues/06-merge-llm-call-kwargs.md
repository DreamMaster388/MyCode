# 06: 合并 LLM 调用参数构造

**要构建什么：** LLM 客户端里三份逐字重复的调用参数构造合并为一处：温度缺省取客户端配置、`max_tokens` 只在客户端配置非空时下发、`tool_choice` 只在工具调用路径下发、其余关键字原样透传。调用方传入的关键字仍被消费，不重复下发。

**阻塞于：** 04。

**状态：** ready-for-agent

- [ ] 非流式、工具调用、流式工具调用三条路径都从同一处构造参数。
- [ ] 温度缺省值来自客户端配置；`max_tokens` 为空时不下发该字段；`tool_choice` 只出现在工具调用路径。
- [ ] 调用方显式传入的 `temperature`/`max_tokens`/`tool_choice` 与以前一样覆盖默认值，且不会被重复下发。
- [ ] 行为基线逐字节不变（含 `agent_config_to_request` 场景的 `temperature`/`max_tokens` 请求体）。
- [ ] `ruff check .` 零告警；测试套件通过。
