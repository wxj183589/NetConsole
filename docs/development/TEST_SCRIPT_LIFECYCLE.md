# V2 测试、脚本与开发工具生命周期规范

> W249 基线：`6fb4573550b1018b5412bf5adad690f8f2b38f1a`（2026-12-31）
>
> 本文是生命周期规则，不是“测试通过”报告。未执行的平台测试必须继续标为
> `NOT VERIFIED`；历史名称不构成删除依据。

## 1. 分类规则

| 分类 | 进入正式 Product | 处理要求 |
| --- | --- | --- |
| `V2_PRODUCT_TEST` | 测试通过正式 Product 入口或 V2 原生 API/四库 | 保留；与当前入口、身份和四库契约同步 |
| `V2_PROTOCOL_GOLDEN` | 否 | 保留有效协议/解析断言；仅从隔离 fixture 或 Raw 证据读取 |
| `COMPAT_DEV_TEST` | 否 | 保留到非 Product 消费者迁移完成；禁止进入冻结 Product |
| `MIGRATION_OFFLINE` | 否 | 保留隔离工具；只读 V1 数据/Raw，禁止作为运行时回退 |
| `PLATFORM_SCOPED` | 否 | 保留显式平台门槛；跳过原因必须可解释，不能当作 PASS |
| `TEMP_DIAGNOSTIC` | 否 | 必须有 owner、输入范围和清理说明；无消费者前不得删除 |

删除或归档必须同时有：直接/间接消费者反向扫描、CI/启动脚本扫描、替代能力、
测试回归和 ROG/相关 owner 确认。仅因文件名包含 `legacy`、`v1`、`uuid` 或
`sqlite` 不得删除。

## 2. 当前基线分类

### 保留：V2 Product 和原生协议断言

- `tests/test_v2_*` 及 `apps/desktop_electron/tests/*product*`：保留为 V2
  Product/原生 owner、四库、Electron IPC 和打包契约测试。
- `tests/fixtures/h3c/**`、`tests/fixtures/device_cli/**` 以及 MR/MESH/Syslog
  golden：保留为协议解析输入；不得把 fixture 数据根当作生产数据根。
- `online_mr_parser`、`job_events`、`process_budget`、`windows_process_tree`
  是 `scripts/build/clean_build_spec.py` 明确列出的 V2 required modules，相关
  测试和实现禁止按目录名退役。

### 保留并隔离：历史语义和迁移工具

- `tests/test_v1_*`、`tests/test_v2_legacy_*`、`tests/support/legacy_*`、
  `tests/support/v2_frozen_legacy_business_golden.json`：保留有效业务断言，
  标记为离线/历史对照，不得成为 Product 入口或默认运行时依赖。
- `scripts/storage/*v1*`、`scripts/storage/*legacy*`、
  `scripts/maintenance/*migration*`、`convert_*`、`reconcile_v1_*`：保留为
  只读迁移/转换工具。输入必须是隔离目录或用户明确指定的历史资产，输出不能
  自动写入 V2 Product 四库。
- `scripts/dev/*ground*`、`scripts/dev/*mesh*`、`scripts/dev/*mr*`：暂保留为
  有范围的诊断/性能工具；没有明确 owner、输入契约和清理证据之前不删除。

### 保留至消费者迁移后：旧 Web/Launcher/Job Center 测试

`tests/test_job_center.py`、`tests/test_task_center.py`、`tests/test_web_host.py`、
`tests/test_launcher.py` 以及直接导入 `netconsole.backend.api`、
`netconsole.backend.electron_runtime`、旧 Ground service 的测试仍有源码或开发
诊断消费者。它们不进入 V2 Product frozen archive，但现在不能安全删除。迁移
时必须先把有效业务断言改写为 `/api/v2/integer/*`、V2 Catalog/owner 和四库
fixture，再删除旧测试及其唯一生产/开发消费者。

### 平台限定：保留，按实际平台报告

当前显式 `skip/skipif/skipIf` 主要是 Windows NTFS/native handle、POSIX isolated
TEST、Node/Electron、符号链接或 bundled `fping` 条件。它们不是无条件忽略：

- Linux 云端只能报告适用的 POSIX/源码检查结果；Windows 专项保持 `NOT VERIFIED`。
- 失败测试不能通过扩大 skip 条件绕过；新增 skip 必须写明平台或资源原因。
- Electron、Renderer 和 Python 测试必须分别执行，不以任一层通过替代另一层。

## 3. CI 与构建命令事实源

当前 `.github/workflows/engineering-hardening.yml` 的命令与锁定版本一致：

- Python 3.13.9，`constraints.txt` + `requirements-dev.txt`；
- pnpm 11.19.0、Node 24，Renderer/Electron 均使用 `--frozen-lockfile`；
- Python 架构/回归、Renderer Vitest/typecheck/build、Electron Vitest/Node
  contracts/typecheck/main build 分开执行；
- V2 分支额外执行四库/采集契约回归和 `scripts/architecture/run_all.py`。

Linux 本地缺少 `pytest` 或 Node/前端依赖时，必须报告为环境未满足，不修改
测试命令或添加绕过。构建脚本 README 仍以
`pnpm --dir apps/desktop_electron run package:v2-product:dual` 为正式入口；
旧 `main.py`、旧 Launcher 和 `/api/v1` 命令仅能在其明确的兼容/诊断范围内使用。

## 4. W249 当前处置结论

| 处置 | 数量 | 结论 |
| --- | ---: | --- |
| 保留 | 现有测试/脚本集合 | 有 V2、协议、迁移、兼容或平台消费者 |
| 迁移 | 0（本轮） | 没有在未迁移消费者前改写共享测试 |
| 归档 | 0（本轮） | 没有证据证明某项已无消费者且可安全移动 |
| 删除 | 0（本轮） | 不以文件名或测试数量制造删除 |

本轮治理动作是把分类、平台证据和删除门槛写入正式开发规范；真正的旧 Web/
Launcher/Job Center 测试迁移必须作为后续独立消费者迁移任务处理，不能在 W249
中伪造完成。

