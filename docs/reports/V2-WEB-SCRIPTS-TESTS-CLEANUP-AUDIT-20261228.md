# NetConsole V2 Web Scripts / Tests Cleanup Audit

审计日期：2026-12-28  
仓库：`wxj183589/NetConsole`  
审计基线：`nc-v2`，完整 SHA `1993999efb03bfd992302a781e430d2899491263`  
审计分支：`audit/v2-web-scripts-tests-cleanup-20261228`  
报告状态：第一轮全面盘点完成；没有执行证据不足的删除。

## 1. 结论摘要

本轮以 `origin/nc-v2` 最新提交建立独立审计分支，并扫描 Git 跟踪文件、Python/Node/Vitest/Playwright 配置、GitHub Actions、模块导入、动态入口、文档引用和近期 Git 历史。

结论如下：

1. 未发现可以仅凭静态证据安全删除的 scripts、tests 或辅助工具；本分支只新增本报告，不修改生产代码、不删除测试、不删除历史迁移能力。
2. V1 字样资产中，历史数据库读取、CSV/工作簿转换、UUID 到整数 ID 映射、WMESH/MR 历史接管、协议解析和迁移验证仍被 V2 测试或生产维护脚本引用，应归入 V2 历史兼容资产。
3. 当前最明确的问题不是“可删除资产”，而是 Electron Node 测试收集不完整：`apps/desktop_electron/vitest.config.ts` 只收集 `tests/**/*.test.ts` 和 `scripts/dev-runtime.test.mjs`；scripts 目录另外 26 个 `*.test.mjs` 不会进入 `pnpm exec vitest run`，但它们仍有测试价值，不能删除来规避问题。
4. `pytest`、Renderer Vitest、Electron Vitest 和构建的完整运行受当前环境缺少依赖限制；这被记录为未完成的运行证据，不作为删除理由。

## 2. 审计基线与方法

执行的主要检查包括：

- `git fetch origin nc-v2`、`git ls-remote`、分支与完整 SHA 核验。
- `git ls-files` 统计 `scripts/`、`tools/`、模块脚本目录、测试目录、fixtures 和配置。
- 全仓库 `rg` 查找文件名、import、package script、CI、pytest/Vitest/Playwright 配置、动态加载和文档引用。
- `git log --follow -- <file>` 检查可疑资产的近期维护历史。
- 对疑似 Node 测试执行直接 `node --test`；对 Python 尝试 `python -m pytest --collect-only -q`。
- `git diff --check` 和工作树状态检查。

已阅读：`AGENTS.md`、`docs/testing/BASELINE.md`、`.github/workflows/engineering-hardening.yml`、现有 `docs/reports/V2-RETIREMENT.md`、`docs/investigations/CW-W001-v1-retirement-matrix.md`、`docs/development/V1-Retirement-Roadmap.md` 与 `docs/development/V1-Data-Preservation-Plan.md`。

## 3. Scripts 与辅助工具盘点

### 3.1 实际数量

| 范围 | 文件数 | 统计口径 |
|---|---:|---|
| `scripts/` | 233 | Git 跟踪文件 |
| `tools/` | 6 | Git 跟踪文件 |
| `apps/desktop_electron/scripts/` | 82 | 含测试、声明、构建及辅助文件 |
| `apps/desktop_renderer/tests/` | 35 | 含 Playwright spec、手工验收辅助及 fixture |
| `apps/desktop_renderer/prototypes/ui-0/` | 17 | 原型测试与原型构建配置 |

`scripts/` 的扩展名统计：Python 204、JavaScript/MJS 10、PowerShell 7、BAT 2、Markdown 9、其他 1。按目录统计：`architecture` 18、`build` 23、`dev` 59、`maintenance` 86、`quality` 11、`storage` 22、`testing` 3、`ui` 7，根目录文件 4。

### 3.2 分类

| 分类 | 数量 | 判断 |
|---|---:|---|
| A：V2 正式资产 | 211 | 架构门禁、构建、开发运行、质量门禁、UI、测试和当前存储工具 |
| B：V2 历史兼容资产 | 21 | V1/V2 历史导入、读取、转换、对账、迁移和验证 |
| C：V1 旧运行时专用资产 | 0 | 未找到可以证明“仅旧运行时且无历史接管职责”的整文件 |
| D：已被新实现完整替代 | 0 | 未找到完整替代且无独特断言/入口的文件 |
| E：无效、损坏或重复 | 0 | 未达到可安全清理证据门槛 |
| F：用途不明确 | 1 | `scripts/dev/check_v2_frozen_bundle_profiles.py`，依赖冻结包基线，需 ROG 确认是否继续维护 |
| G：临时生成物 | 0 | 未把 Git 跟踪的正式工具误判为生成物 |

### 3.3 必须保留的历史兼容脚本

以下 8 个 `scripts/storage/` 文件属于历史接管链路：

```text
build_v1_v2_history_import_plan.py
convert_v1_device_static.py
import_v1_quick_ping_history.py
inventory_v1_v2_history.py
query_v1_switch_observations.py
reconcile_v1_ground_wmesh.py
reconcile_v1_mr_raw.py
verify_v1_ping_history.py
```

维护目录中的历史迁移/重建脚本也没有删除证据，包括 `convert_site_legacy_fields.py`、`device_inventory_migration.py`、`legacy_schema_evidence.py`、`migrate_legacy_runtime_data.py`、`mr_archive_migration.py`、`rail_infrastructure_migration.py`、`raw_registry_migration.py`、`rebuild_legacy_optical.py`、`reconcile_candidate_optical.py`、三个 `rehearse_legacy_site_*` 脚本，以及 `scripts/dev/ground_unattended_legacy_replay.py`。

证据：对应 Python 测试直接 import 这些模块；`rebuild_site_facts.py`、`rebuild_site_data.py` 继续调用其中一部分；`config/architecture/direct_sql_access.yaml`、`config/storage_registry.yaml`、`config/ci/baseline_failures.yaml` 登记相关入口；近期 `git log --follow` 仍有维护提交。因此全部归 B，而不是按文件名退役。

## 4. Tests 与 fixtures 盘点

### 4.1 实际数量

| 范围 | 文件数 | 细分 |
|---|---:|---|
| `tests/` | 924 | Python、fixtures、golden、support 与文档等全部 Git 跟踪文件 |
| `tests/` Python | 844 | 819 个 `test_*.py`、1 个 `conftest.py`、24 个其他 Python/support 文件 |
| `tests/fixtures/` | 65 | 测试输入和历史兼容样本 |
| `tests/support/` | 25 | 测试辅助模块和冻结 golden |
| `apps/desktop_renderer` 测试资产 | 410 | 400 个 `src` spec，10 个视觉 `*.spec.ts`，另含手工辅助/fixture |
| `apps/desktop_electron` 测试资产 | 81 | 54 个 `tests/*.test.ts`，27 个 `scripts/*.test.mjs` |
| 汇总测试资产 | 1,415 | `924 + 410 + 81`，按上述项目报告口径 |

`tests/` 子目录文件数：`architecture` 4、`quality` 9、`smoke` 4（其中 `smoke/snmp` 3）、`storage` 11、`support` 25、`fixtures` 65、`golden` 6；其余为根目录测试文件。

### 4.2 分类

| 分类 | 数量 | 判断 |
|---|---:|---|
| A：V2 正式测试资产 | 1,383 | 当前 Python、Renderer、Electron、架构、API、数据库、集成、回归及测试辅助资产 |
| B：V2 历史兼容资产 | 30 | 22 个历史接管测试，加上 8 个 legacy/frozen support 文件 |
| C：V1 旧运行时专用资产 | 1 | `tests/test_windows_quick_ping_legacy_product.py`，显式 opt-in、Windows 产品比较测试 |
| D：已被新实现完整替代 | 0 | 无法证明完整替代 |
| E：无效、损坏或重复 | 0 | 未发现可直接删除者 |
| F：用途不明确 | 1 | `apps/desktop_electron/scripts/persistent-catalog-launch.test.mjs`；实际入口仍 import 它覆盖的 launch 模块，暂保留 |
| G：临时生成物 | 0 | 未发现应删除的正式测试资产 |

### 4.3 V1/V2 历史接管测试（B）

以下测试仍服务于 V2 历史读取、迁移和一致性验证：

```text
tests/storage/test_build_v1_v2_history_import_plan.py
tests/test_history_store_cutover_compat.py
tests/test_isolated_legacy_site_ground_migration.py
tests/test_isolated_legacy_site_ground_syslog_migration.py
tests/test_isolated_legacy_site_task_migration.py
tests/test_legacy_mesh_v1_application_service.py
tests/test_legacy_mesh_v1_reader.py
tests/test_legacy_runtime_data_tools.py
tests/test_legacy_schema_evidence.py
tests/test_mesh_legacy_read_only.py
tests/test_mr_archive_migration.py
tests/test_v1_device_static_conversion.py
tests/test_v1_mr_raw_reconciliation.py
tests/test_v1_switch_observation_query.py
tests/test_v1_v2_history_inventory.py
tests/test_v2_imported_quick_ping_history.py
tests/test_v2_legacy_observation.py
tests/test_v2_legacy_segment_intake.py
tests/test_v2_legacy_wmesh_conversion.py
tests/test_v2_legacy_wmesh_history.py
tests/test_v2_legacy_wmesh_test_history.py
tests/test_verify_v1_ping_history.py
```

这些测试覆盖 V1 数据库读取、静态数据转换、UUID/整数 ID 接管、WMESH/MR 历史、Quick Ping 历史、协议/观察记录和迁移结果。`tests/support/` 中带 `legacy` 的 8 个文件也作为兼容 fixture/support 资产保留。

## 5. 重复、失效与调用关系证据

没有按照文件名、目录名或 `legacy`/`v1` 字样直接删除。对候选资产逐一检查了：

- Git 跟踪状态和全仓库引用；
- `package.json` scripts、Vitest/Playwright/pytest 配置；
- GitHub Actions 任务入口；
- Python import、Node import、动态加载和文档/人工执行说明；
- 历史报告与 `git log --follow`；
- 新实现是否真正覆盖独特断言和调用链。

检查结果：没有发现同时满足“无调用者、无 CI/配置/文档入口、无独特断言、已有完整替代、且近期无维护”的文件。因此建议清理清单为空。

特别保留的疑似旧资产：

- `tests/test_windows_quick_ping_legacy_product.py`：仅 Windows、显式环境变量 opt-in；不能因此删除历史 Quick Ping 产品比较能力。
- `scripts/dev/check_v2_frozen_bundle_profiles.py`：依赖冻结包基线，虽需要确认维护策略，但此前冻结兼容矩阵要求保留。
- `apps/desktop_renderer/prototypes/ui-0/`：被 UI redesign 文档、原型 README 和配置引用。
- Renderer 手工验收辅助脚本（D217/D221/D222、phase588、source-electron-route-acceptance）：被验收文档引用，不能当作孤立脚本。

## 6. CI、测试配置与入口问题

### 6.1 已确认的 CI 入口

`.github/workflows/engineering-hardening.yml` 使用的入口均已核对，没有发现引用不存在文件的 stale CI 任务。当前工作流覆盖：

- architecture contract：`scripts.quality.run_architecture_green_gates`、`scripts/architecture/run_all.py` 和 baseline audit；
- Python regression：V2 integer foundation、collection engine/scheduler、多源 capture、persistent task/AP/switch、unattended history export 及 baseline-aware pytest；
- Renderer：完整 Vitest、`vue-tsc`、Vite build；
- Electron：`pnpm exec vitest run`、TypeScript、`node scripts/build.mjs`；
- main contract、docs/diff、baseline debt 和 blocking gates。

### 6.2 配置问题

`apps/desktop_electron/vitest.config.ts` 当前为：

```ts
include: ['tests/**/*.test.ts', 'scripts/dev-runtime.test.mjs']
```

因此 `apps/desktop_electron/scripts/` 的 27 个 Node `*.test.mjs` 中只有 `dev-runtime.test.mjs` 被 Electron 的 Vitest 入口收集，另外 26 个不属于 `pnpm exec vitest run` 的自动收集范围。它们被直接 `node --test` 执行时仍有 171 个子测试，其中 151 通过、16 失败、4 跳过；失败主要是 Linux 环境下 Windows 路径/`cmd.exe`/可执行文件断言，以及缺少 `esbuild`。这证明它们不是“无效重复文件”，而是未纳入统一 CI 的测试资产。

建议 ROG 决定是否：

1. 将可在 Node 环境运行的 scripts tests 纳入明确的 Vitest/Node CI 任务；或
2. 明确保留为 Windows/打包专项手动入口，并在测试规范中登记，不要静默删除。

## 7. 测试执行结果

### 7.1 已执行

| 检查 | 结果 |
|---|---|
| Electron scripts Node tests（排除已在 Vitest include 的 `dev-runtime.test.mjs`） | 171 子测试：151 passed、16 failed、4 skipped；失败为环境/平台/依赖相关，未以删除解决 |
| `python -m pytest --collect-only -q` | 未运行成功：当前环境无 `pytest` 模块（`No module named pytest`） |
| Git 工作树与分支 | 独立审计分支；报告前无生产文件修改 |
| `git diff --check` | 通过 |

### 7.2 未执行或受限

当前工作区没有 `node_modules`，因此没有安装依赖，也没有声称 Renderer/Electron Vitest、Playwright、TypeScript 或生产构建已通过。Python pytest 依赖也未安装。完整测试应由 ROG 在具备项目依赖和 Windows 打包环境的节点补跑。

## 8. 建议清理清单

### 8.1 当前可执行清理

无。证据明确的安全删除项为 0。

### 8.2 REVIEW / 等待 ROG 确认

1. `scripts/dev/check_v2_frozen_bundle_profiles.py`：确认冻结包基线是否仍是发布/回归契约；确认前不得删除。
2. Electron scripts 目录 26 个未被 Vitest 自动收集的 Node tests：先决定 CI 入口和 Windows 专项策略；不能以“未被收集”作为删除理由。
3. `tests/test_windows_quick_ping_legacy_product.py`：确认历史 Quick Ping 产品比较是否仍有验收价值；现状为 opt-in，建议保留直到替代证据完成。
4. `apps/desktop_renderer/prototypes/ui-0/`：由 UI 负责人确认原型是否归档；当前仍有文档和配置引用。

## 9. 已清理文件及证据

本分支已清理文件：**0**。

原因：本专项要求每个删除文件必须同时具备调用关系、替代实现、配置/CI 独立性和测试证据。当前没有文件满足全部条件。保守不删不会隐藏测试失败，也不影响后续由 ROG 做定向决策。

## 10. 需要 ROG 本地确认的事项

1. 是否把 Electron scripts 下 26 个未自动收集的 Node tests 纳入正式 CI；如果不纳入，应登记为 Windows/打包专项入口。
2. 冻结 bundle profile 检查脚本所对应的基线是否仍是发布契约。
3. Windows Quick Ping legacy product 测试的最终退役门槛，以及 V2 替代测试的唯一断言映射。
4. UI-0 原型和五个手工 Renderer 验收脚本的归档/保留责任人。
5. 在依赖齐全节点补跑 pytest、Renderer/Electron Vitest、Playwright、TypeScript、构建和 Windows packaging smoke，再决定是否形成第二轮精确清理批次。

## 11. 交付边界

本次只新增此审计报告，未修改 `nc-v2` 正式分支，未修改生产业务代码，未删除历史数据、迁移能力或有效回归测试，未执行 `git clean -fdx`、批量目录删除或强制推送，也未创建未经审查的生产 PR。

