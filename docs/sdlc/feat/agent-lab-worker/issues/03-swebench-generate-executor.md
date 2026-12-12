# 03: swebench 生成执行器

**要构建什么：** 领取生成任务后，worker 用任务里的完整 SWE-bench 实例执行现有单实例生成路径，返回补丁、状态/错误、步数、token/usage、诊断与上下文用量；结果带 agent_config_id。safety 只留占位，不参与领取。

**阻塞于：** 02。

**状态：** ready-for-agent

- [ ] 生成执行器把完整实例交给现有单实例生成入口，不复制一份生成逻辑。
- [ ] 生成结果含 model_patch、状态/错误、步数、token/usage、时长、诊断与上下文用量，并回显 agent_config_id。
- [ ] 结果不含 resolved、experiment、arm 等平台字段。
- [ ] 生成过程中的镜像、容器或 agent 异常收敛为 status=error 的结果，不让 worker 进程崩溃。
- [ ] safety 只留占位类，不注册、不可被 claim 分配；未启用的执行器不出现在能力列表。
- [ ] 臂配置不再携带 worker 段。
- [ ] 用假单实例生成入口测试任务透传与结果形状，不启动 Docker 或 LLM。
