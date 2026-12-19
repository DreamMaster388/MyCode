# 项目约定

## 环境
本项目python环境使用agent_env

## 已知无法在本环境运行的测试

以下 24 个测试在本机因环境限制必然 ERROR，与代码改动无关，后续 agent 不要运行它们：

- 原因：夹具在 `$HOME`（`/home/lyd`）下 `tempfile.mkdtemp(...)` 建临时目录被 `PermissionError` 拒绝。
- `test/sandbox/test_landlock_exec.py`（12 个）：`test_read_inside_read_roots_allowed`、`test_write_inside_allowed`、`test_read_outside_read_roots_denied`、`test_write_outside_denied`、`test_dev_null_allowed`、`test_read_only_blocks_workspace_write`、`test_env_wrapper_cannot_bypass`、`test_explicit_file_read_root_allowed`、`test_python_runs_under_read_fence`、`test_python_from_path_runs_under_read_fence`、`test_rg_version_runs_under_read_fence`、`test_common_commands_start_under_converged_read_roots`
- `test/sandbox/test_wrap_argv.py`（6 个）：`test_wrap_cat_reads_workspace_file`、`test_wrap_rg_searches_workspace`、`test_wrap_rg_lists_files`、`test_wrap_sh_writes_workspace_file`、`test_wrap_read_outside_read_roots_denied`、`test_wrap_write_outside_write_roots_denied`
- `test/tools/test_bash_access.py`（6 个）：`test_build_writes_workspace`、`test_build_denies_outside_write`、`test_plan_denies_workspace_write`、`test_trusted_reads_outside_but_still_denies_outside_write`、`test_kernel_sandbox_off_runs_unwrapped`、`test_fail_closed_when_no_backend`

跑全量测试时排除它们（这三个文件里其余 12 个纯逻辑测试仍可运行，不要整文件忽略）：

```
python -m pytest test \
  --deselect test/sandbox/test_landlock_exec.py::test_read_inside_read_roots_allowed \
  --deselect test/sandbox/test_landlock_exec.py::test_write_inside_allowed \
  --deselect test/sandbox/test_landlock_exec.py::test_read_outside_read_roots_denied \
  --deselect test/sandbox/test_landlock_exec.py::test_write_outside_denied \
  --deselect test/sandbox/test_landlock_exec.py::test_dev_null_allowed \
  --deselect test/sandbox/test_landlock_exec.py::test_read_only_blocks_workspace_write \
  --deselect test/sandbox/test_landlock_exec.py::test_env_wrapper_cannot_bypass \
  --deselect test/sandbox/test_landlock_exec.py::test_explicit_file_read_root_allowed \
  --deselect test/sandbox/test_landlock_exec.py::test_python_runs_under_read_fence \
  --deselect test/sandbox/test_landlock_exec.py::test_python_from_path_runs_under_read_fence \
  --deselect test/sandbox/test_landlock_exec.py::test_rg_version_runs_under_read_fence \
  --deselect test/sandbox/test_landlock_exec.py::test_common_commands_start_under_converged_read_roots \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_cat_reads_workspace_file \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_rg_searches_workspace \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_rg_lists_files \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_sh_writes_workspace_file \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_read_outside_read_roots_denied \
  --deselect test/sandbox/test_wrap_argv.py::test_wrap_write_outside_write_roots_denied \
  --deselect test/tools/test_bash_access.py::test_build_writes_workspace \
  --deselect test/tools/test_bash_access.py::test_build_denies_outside_write \
  --deselect test/tools/test_bash_access.py::test_plan_denies_workspace_write \
  --deselect test/tools/test_bash_access.py::test_trusted_reads_outside_but_still_denies_outside_write \
  --deselect test/tools/test_bash_access.py::test_kernel_sandbox_off_runs_unwrapped \
  --deselect test/tools/test_bash_access.py::test_fail_closed_when_no_backend
```

## 开发阶段兼容性

本项目仍处于开发阶段，没有需要保留的已保存旧会话。开发时不要为旧版本保存的会话、缓存或配置文件设计兼容逻辑、迁移代码或兼容测试；直接按当前数据模型和接口演进。

除非用户明确要求，否则不要保留旧格式分支、兼容字段或回退路径；相关测试也按当前格式编写。

## 项目适用范围

本项目只适用于linux系统，不要对其它的系统作兼容

## 项目当前目标

在一个固定的行为基线上做一次大范围的重构，目的是让代码更简洁更容易维护，所有改动都不能改变行为基线

## 重构的目标

需要保留codeagent核心以及worker，其它的可看情况丢弃
