# NetConsole V2 第二轮 Scripts / Tests 生命周期审计

审计日期：2026-12-28
仓库：wxj183589/NetConsole
审计分支：audit/v2-web-scripts-tests-cleanup-20261228
第一轮提交：c6ca258ccdbf12024190cf863d07b002f56e661b
第一轮基线：nc-v2@1993999efb03bfd992302a781e430d2899491263
本轮性质：增量生命周期审计，不重写第一轮报告，不重复第一轮全仓库计数。

## 1. 本轮结论

1. 26 个 Electron Node 测试全部有当前 V2 实现的 import 或源码契约引用，且最近一次提交集中在 2026-12-21 至 2026-12-28；没有发现可安全删除的测试。
2. 26 个文件直接使用 node:test，当前没有正式 package script 或 GitHub Actions 步骤收集它们；它们应作为独立 Node 测试门禁接入，而不是强行改写成 Vitest。
3. 逐文件执行得到 171 项：151 passed、16 failed、4 skipped。失败集中在 Windows TEST 路径、cmd.exe/Windows packaging 和本地缺少 esbuild；不是过期资产证据。
4. 第一轮 233 个 scripts 的文件级生命周期矩阵在附录中完整列出：历史兼容脚本 21 个保留；冻结 bundle 检查 1 个列 D；其余 211 个保留为当前 V2/开发/诊断资产。本轮 A 类安全删除名单为空。
5. 发现真实的 V1 默认运行耦合：Electron 无参数入口仍 dispatch 到 legacy 并 require src/main/index.ts；scripts/package.mjs 无参数仍设置 rendererProfile=v1。该问题应列为 B 类迁移项，而不是删除文件绕过。
6. persistent-catalog-launch.mjs 不是 V1 专属文件：它被 V2 Catalog、Product child、批量采集、配置、SFTP、迁移/导入动作和多组测试共同 import。只能迁移其 legacy dispatch 分支，不能整体删除。

## 2. 本轮证据范围

本轮仅针对第一轮报告指出的收集缺口和 V1 默认入口做增量核验：

- 确认分支仍为 audit/v2-web-scripts-tests-cleanup-20261228，工作树初始干净。
- 读取 apps/desktop_electron/vitest.config.ts、package.json、engineering-hardening.yml 以及 26 个 Node 测试源文件。
- 对每个 Node 测试执行 node --test 单文件命令，并记录退出码、测试总数、通过、失败、跳过。
- 检查每个文件的 import、动态 import、当前被测源码、Git 最近提交和 CI/文档引用。
- 对 Electron entry.ts、main/index.ts、build.mjs、package.mjs、dev.mjs 做调用链核对。
- 未访问 V1/V2 数据目录，未修改生产业务代码，未安装依赖，不修改 ROG 本地工作区或虚拟环境。

第一轮数量 233 scripts、1,415 tests 的完整盘点结果直接引用第一轮报告；本轮不重复估算或重写这些总量。

## 3. Scripts 完整生命周期矩阵

### 3.1 分类汇总

| 生命周期类别 | 数量 | 处置 |
|---|---:|---|
| A：可以安全删除 | 0 | 没有文件同时满足无调用、无 CI/配置/文档入口、无独特断言和有完整替代 |
| B：建议修复或迁移 | 0 个可直接删脚本；4 个当前入口/配置迁移点 | 迁移默认 Electron 入口和默认 V1 packaging profile 后再重新评估 |
| C：需要保留 | 232 | 211 个当前 V2/开发/质量/构建/诊断资产 + 21 个历史兼容资产 |
| D：证据不足，暂不处理 | 1 | scripts/dev/check_v2_frozen_bundle_profiles.py |

### 3.2 233 个 scripts 文件级矩阵

下面是本轮使用的完整文件级清单。C 表示保留，不表示所有文件都是生产运行时；开发基准、人工诊断、构建工具和历史接管工具均保留其独立语义。D 表示只需 ROG 决定冻结基线是否仍有效，未删除。

~~~text
C｜V2 当前正式/开发/构建/测试/诊断资产
scripts/README.md
scripts/architecture/README.md
scripts/architecture/__init__.py
scripts/architecture/check_architecture_boundaries.py
scripts/architecture/check_device_command_hardcoding.py
scripts/architecture/check_direct_sql_access.py
scripts/architecture/check_dynamic_chart_stability.py
scripts/architecture/check_forbidden_imports.py
scripts/architecture/check_orphan_modules.py
scripts/architecture/check_product_architecture.py
scripts/architecture/check_removed_features.py
scripts/architecture/check_runtime_paths.py
scripts/architecture/check_storage_registry.py
scripts/architecture/check_ui_business_logic.py
scripts/architecture/checks.py
scripts/architecture/cli.py
scripts/architecture/guard_core.py
scripts/architecture/run_all.py
scripts/architecture/typescript_ast.mjs
scripts/backfill_ap_optical_treatment_events.py
scripts/build/README.md
scripts/build/build_config.py
scripts/build/build_edition_installers.py
scripts/build/build_installer.py
scripts/build/build_metadata.py
scripts/build/build_release.bat
scripts/build/build_release.py
scripts/build/check_packaged_runtime.py
scripts/build/check_runtime_deps.py
scripts/build/clean_build_spec.py
scripts/build/generate_sbom.py
scripts/build/package_local.ps1
scripts/build/package_windows.bat
scripts/build/package_windows.ps1
scripts/build/prepare_electron_edition.py
scripts/build/prepare_rc_stage.py
scripts/build/pyinstaller_artifact_inventory.py
scripts/build/release.py
scripts/build/smoke_frozen_device_database.py
scripts/build/smoke_production_ap_identity_startup.py
scripts/build/sync_runtime_changelog.py
scripts/build/validate_runtime_tools.ps1
scripts/build/web_frontend_meta.py
scripts/check_workspace_layout.py
scripts/dev/README.md
scripts/dev/b13_optical_keyset_probe.py
scripts/dev/b13_sqlite_journal_probe.py
scripts/dev/benchmark_mesh_link_export.py
scripts/dev/benchmark_v2_collect_only_product.py
scripts/dev/benchmark_v2_collection_engine_a.py
scripts/dev/benchmark_v2_integer_history_repository.py
scripts/dev/benchmark_v2_product_repository.py
scripts/dev/benchmark_v2e_ground_event_index.py
scripts/dev/benchmark_v2e_mesh_archive_rust.py
scripts/dev/benchmark_v2e_mesh_existing_history.py
scripts/dev/benchmark_v2e_mesh_staged_reads.py
scripts/dev/capture_ui_preview.mjs
scripts/dev/check_v2e_mesh_derived_id_scope.py
scripts/dev/confirm_owned_save_dialog.ps1
scripts/dev/console_sftp_fixture.py
scripts/dev/console_stable_simulator.py
scripts/dev/d211_archive_copy_check.py
scripts/dev/d211_archive_inventory.py
scripts/dev/d211_archive_sql_baseline.py
scripts/dev/d225_cdp.mjs
scripts/dev/d2_real_data_readonly_audit.py
scripts/dev/e04_site_context_profile.py
scripts/dev/ground_r3_short_stress.py
scripts/dev/ground_sql_profile_20261115.py
scripts/dev/ground_unattended_r2_3_1_simulation.py
scripts/dev/ground_unattended_r2_3_2_gui_capture.mjs
scripts/dev/ground_unattended_r2_3_2_latency_scenarios.py
scripts/dev/ground_unattended_r2_3_2_long_stability.py
scripts/dev/ground_unattended_r2_3_3_gui_latency_capture.mjs
scripts/dev/ground_v2_cdp.mjs
scripts/dev/ground_v2_soak.py
scripts/dev/ground_v2_system_validation.py
scripts/dev/job_center_sql_profile_20261116.py
scripts/dev/nc-dev-mcp-requirements.txt
scripts/dev/nc_dev_capabilities.py
scripts/dev/nc_dev_mcp.py
scripts/dev/nc_storage_startup_phase_c_benchmark.py
scripts/dev/nc_storage_v2_poc.py
scripts/dev/phase587_device_archive_electron.mjs
scripts/dev/phase587_device_archive_fixture.py
scripts/dev/phase587_restart_acceptance.mjs
scripts/dev/raw_evidence_archive_poc.py
scripts/dev/raw_evidence_archive_stream_benchmark.py
scripts/dev/raw_evidence_archive_stream_poc.py
scripts/dev/renderer_stability.mjs
scripts/dev/replay_raw_capture.py
scripts/dev/run_fping_v5_smoke.py
scripts/dev/run_v2_native_ground_acceptance.py
scripts/dev/set_acceptance_display.ps1
scripts/dev/sql_phase3_profile_20261118.py
scripts/dev/sql_read_sharing_profile_20261117.py
scripts/dev/syslog_loopback_profile_20261116.py
scripts/dev/tray_site_sync_e2e.ps1
scripts/dev/v2_history_sqlite_benchmark.py
scripts/dev/v2_shadow_chunk_benchmark.py
scripts/dev/verify_readonly_device_tasks.py
scripts/maintenance/README.md
scripts/maintenance/analyze_task_payloads_dev.py
scripts/maintenance/audit_commands.py
scripts/maintenance/audit_lifecycle_dev.py
scripts/maintenance/audit_mesh_database_cleanup.py
scripts/maintenance/audit_nc_field_018_019.py
scripts/maintenance/audit_rail_engineering_baseline.py
scripts/maintenance/audit_raw_registry_reconciliation.py
scripts/maintenance/audit_sites.py
scripts/maintenance/audit_task_storage_integrity.py
scripts/maintenance/audit_tasks_db_space.py
scripts/maintenance/backfill_trackside_ap_station_identity.py
scripts/maintenance/benchmark_mesh_analysis_loading.py
scripts/maintenance/benchmark_mesh_business.py
scripts/maintenance/benchmark_tasks_db_governance.py
scripts/maintenance/build_release_site_schema.py
scripts/maintenance/build_site_storage_optimization_impact.py
scripts/maintenance/check_desktop_bootstrap.py
scripts/maintenance/check_online_mr_session_state.py
scripts/maintenance/clean_generated_artifacts.py
scripts/maintenance/clean_test_artifacts.py
scripts/maintenance/cleanup_retired_tasks.py
scripts/maintenance/close_task_result_ref_only.py
scripts/maintenance/collect_global_storage_inventory.py
scripts/maintenance/compact_task_result_production.py
scripts/maintenance/compact_task_result_storage.py
scripts/maintenance/confirm_rail_ap_intervals.py
scripts/maintenance/diagnose_server_hdd.py
scripts/maintenance/diagnose_sqlite_consistency.py
scripts/maintenance/diagnostic_data_root_guard.py
scripts/maintenance/ensure_v2_collection_schema.py
scripts/maintenance/finalize_site_storage_audit.py
scripts/maintenance/import_ap_design_workbook.py
scripts/maintenance/incremental_device_recovery.py
scripts/maintenance/incremental_online_mr_recovery.py
scripts/maintenance/incremental_site_diff.py
scripts/maintenance/integrate_candidate_dataroot.py
scripts/maintenance/manage_task_result_rollout.py
scripts/maintenance/migrate_task_result_blobs.py
scripts/maintenance/migrate_unified_data_root.py
scripts/maintenance/preview_hangde_ap_design.py
scripts/maintenance/preview_rail_node_alias_recovery.py
scripts/maintenance/preview_rail_section_recovery.py
scripts/maintenance/produce_production_current_head_evidence.py
scripts/maintenance/production_cutover_runtime_smoke.py
scripts/maintenance/production_database_maintenance.py
scripts/maintenance/profile_task_event_retention.py
scripts/maintenance/profile_task_schema.py
scripts/maintenance/profile_tasks_db.py
scripts/maintenance/rebuild_line9_phase1_fixture.py
scripts/maintenance/rebuild_mesh_parsed_data.py
scripts/maintenance/rebuild_site_data.py
scripts/maintenance/rebuild_site_facts.py
scripts/maintenance/reconcile_raw_orphans.py
scripts/maintenance/recover_site_databases.py
scripts/maintenance/rehearse_database_footprint.py
scripts/maintenance/remap_mesh_identity.py
scripts/maintenance/repair_nc_field_018_019.py
scripts/maintenance/restore_single_site.py
scripts/maintenance/retire_unmanaged_storage.py
scripts/maintenance/run_d225_electron_acceptance.py
scripts/maintenance/run_packaged_log_soak.ps1
scripts/maintenance/stage_rail_engineering.py
scripts/maintenance/task_result_maintenance.py
scripts/maintenance/task_worktree.py
scripts/maintenance/tasks_db_compaction.py
scripts/maintenance/test_rail_transit_base_data_apply.py
scripts/maintenance/test_trackside_ap_plan_endpoint_stability.py
scripts/maintenance/upgrade_ap_extension_schema.py
scripts/maintenance/upgrade_task_cleanup_schema.py
scripts/maintenance/validate_integrated_site_package.py
scripts/maintenance/validate_migrated_candidate.py
scripts/maintenance/validate_storage_no_reinflation.py
scripts/maintenance/verify_restored_site.py
scripts/quality/README.md
scripts/quality/baseline_aware_pytest.py
scripts/quality/baseline_debt_audit.py
scripts/quality/check_change_impact.py
scripts/quality/check_directory_readmes.py
scripts/quality/check_repository_root_layout.py
scripts/quality/local_gate.py
scripts/quality/measure_v2_product_lines.py
scripts/quality/run_architecture_green_gates.py
scripts/quality/run_main_contract_smoke.py
scripts/quality/run_storage_targeted_gate.py
scripts/scan_local_device_compatibility.py
scripts/storage/README.md
scripts/storage/analyze_backups.py
scripts/storage/analyze_history_db.py
scripts/storage/analyze_rail_transit.py
scripts/storage/analyze_site_storage.py
scripts/storage/analyze_sites_root.py
scripts/storage/analyze_sqlite_size.py
scripts/storage/audit_engineering_state.py
scripts/storage/audit_site.py
scripts/storage/generate_storage_deep_analysis.py
scripts/storage/generate_storage_lifecycle_report.py
scripts/storage/generate_storage_report.py
scripts/storage/generate_storage_retention_policy.py
scripts/storage/report_large_files.py
scripts/testing/README.md
scripts/testing/check_rc_packaged_identity.mjs
scripts/testing/verify_rc_owned_stage.py
scripts/ui/README.md
scripts/ui/check_column_definitions.py
scripts/ui/check_hardcoded_column_widths.py
scripts/ui/check_table_alignment.py
scripts/ui/check_table_contracts.py
scripts/ui/export_table_inventory.py
scripts/ui/table_guard.py

C｜V2 历史兼容资产
scripts/dev/ground_unattended_legacy_replay.py
scripts/maintenance/convert_site_legacy_fields.py
scripts/maintenance/device_inventory_migration.py
scripts/maintenance/legacy_schema_evidence.py
scripts/maintenance/migrate_legacy_runtime_data.py
scripts/maintenance/mr_archive_migration.py
scripts/maintenance/rail_infrastructure_migration.py
scripts/maintenance/raw_registry_migration.py
scripts/maintenance/rebuild_legacy_optical.py
scripts/maintenance/reconcile_candidate_optical.py
scripts/maintenance/rehearse_legacy_site_ground.py
scripts/maintenance/rehearse_legacy_site_ground_syslog.py
scripts/maintenance/rehearse_legacy_site_tasks.py
scripts/storage/build_v1_v2_history_import_plan.py
scripts/storage/convert_v1_device_static.py
scripts/storage/import_v1_quick_ping_history.py
scripts/storage/inventory_v1_v2_history.py
scripts/storage/query_v1_switch_observations.py
scripts/storage/reconcile_v1_ground_wmesh.py
scripts/storage/reconcile_v1_mr_raw.py
scripts/storage/verify_v1_ping_history.py

D｜用途/基线待 ROG 确认
scripts/dev/check_v2_frozen_bundle_profiles.py
~~~

### 3.3 历史兼容脚本

以下文件继续服务 V2 历史接管，不属于 V1 旧运行时删除范围：

- storage：build_v1_v2_history_import_plan.py、convert_v1_device_static.py、import_v1_quick_ping_history.py、inventory_v1_v2_history.py、query_v1_switch_observations.py、reconcile_v1_ground_wmesh.py、reconcile_v1_mr_raw.py、verify_v1_ping_history.py。
- maintenance：convert_site_legacy_fields.py、device_inventory_migration.py、legacy_schema_evidence.py、migrate_legacy_runtime_data.py、mr_archive_migration.py、rail_infrastructure_migration.py、raw_registry_migration.py、rebuild_legacy_optical.py、reconcile_candidate_optical.py、rehearse_legacy_site_ground.py、rehearse_legacy_site_ground_syslog.py、rehearse_legacy_site_tasks.py。
- dev：ground_unattended_legacy_replay.py。

调用证据沿用第一轮核验：对应 tests 直接 import；rebuild_site_facts.py/rebuild_site_data.py 继续调用其中部分；storage/architecture/CI 注册表登记相关入口；近期 Git 历史仍有维护提交。保留迁移和历史读取能力，不删除历史数据。

## 4. V1 专属运行依赖清单

| 资产/入口 | 当前证据 | 生命周期结论 |
|---|---|---|
| apps/desktop_electron/src/main/entry.ts:4-6 | 无 v2-product 或 v2-persistent-catalog 参数时返回 legacy，随后 require('./index') | B：迁移默认入口；现阶段不能删除 |
| apps/desktop_electron/src/main/index.ts | 由 entry.ts 的 legacy 分支加载；同时被 config.test.ts、gpu-diagnostics.test.ts 读取源码 | B/C：作为旧默认主进程保留到入口迁移完成，相关保护测试暂保留 |
| apps/desktop_electron/package.json:10,19-21,28-29,34-37 | dev、start、build、package:prepare、package:dir、package:portable/full 等无参数命令没有选择 V2 product | B：改为显式 V2 入口或明确命名 legacy 兼容命令 |
| apps/desktop_electron/scripts/package.mjs:21-24 | 无参数时 rendererProfile 设为 v1；只有 --v2-product 才走 V2 profile | B：默认构建 profile 需要 ROG 决定迁移策略 |
| apps/desktop_electron/scripts/build.mjs:159-177 | 无参数构建通用 entry.ts；--v2-product 才生成独立 V2 Product launcher | B：默认构建应与正式 V2 发行入口对齐，迁移前不能删通用 build |
| apps/desktop_electron/scripts/persistent-catalog-launch.mjs | 被 persistent-catalog-entry、first-run、switch-batch、credential dialog、多个 action 和测试 import；仅 dispatch 中 legacy 分支属于旧默认路由 | C + B：保留共享 V2 逻辑，只迁移 legacy route |
| apps/desktop_electron/tests/config.test.ts、gpu-diagnostics.test.ts | 直接读取 main/index.ts 的当前契约 | C：入口迁移后重映射断言，当前不得删除 |

“V1 专属运行依赖”在本轮被限定为默认 legacy 路径，不把历史解析、V2 Catalog、V2 Product child 或共享安全校验误报为 V1 资产。

## 5. 26 个 Electron Node 测试逐项生命周期矩阵

执行口径：逐文件执行 node --test；结果格式为 测试数/通过/失败/跳过。所有文件均为 C（保留）；入口建议均为 B（新增独立 Node 门禁），不代表删除。

| 文件 | 当前覆盖 | 结果 | 入口建议 | 结论 |
|---|---|---:|---|---|
| integer-runtime-contract.test.mjs | V2 整数运行时 argv、stdin handshake、认证 ready/health、Static snapshot、ID/来源/超时拒绝 | 13/0/12/1 | 独立 Node 门禁；Windows TEST 根 | C，失败是 Linux 路径前置校验 |
| integer-runtime-quick-ping.test.mjs | Quick Ping/Heartbeat typed scope、真实隔离 launcher、回收 | 4/2/0/2 | 独立 Node 门禁；Windows 条件测试 | C |
| integer-runtime-syslog.test.mjs | Syslog scope、UDP/TCP 同端口、Raw/SQLite 冷证据 | 2/1/0/1 | 独立 Node 门禁；Windows 条件测试 | C |
| integer-runtime-window.test.mjs | V2 hidden BrowserWindow、trusted Vue、Static 失败清理、HTML 转义 | 7/7/0/0 | 独立 Node 门禁 | C |
| persistent-catalog-batch-concurrency.test.mjs | Catalog 各 collection kind admission、AC transient status | 3/3/0/0 | 独立 Node 门禁 | C |
| persistent-catalog-export-action.test.mjs | Static export opaque name、父目录、确认和 owner 权限 | 3/3/0/0 | 独立 Node 门禁 | C |
| persistent-catalog-import-action.test.mjs | Static preview/confirmation、schema 5-8、失败和 stale 防写 | 9/9/0/0 | 独立 Node 门禁 | C |
| persistent-catalog-launch.test.mjs | V2 dispatch、Catalog/Product child、认证 scope、Tasks/History/Raw、shutdown/recovery | 36/36/0/0 | 独立 Node 门禁 | C；shared launcher 保护 |
| persistent-catalog-mesh-return-menu.test.mjs | MR/AC Mesh-Link return menu 去重 | 2/2/0/0 | 独立 Node 门禁 | C |
| persistent-catalog-switch.test.mjs | A-B-A owner/window/child lifecycle、copy/reopen、fresh tokens、close proof | 27/27/0/0 | 独立 Node 门禁 | C |
| persistent-config-export.test.mjs | 同地址整数 snapshot、hash、覆盖/错误响应拒绝 | 2/2/0/0 | 独立 Node 门禁 | C |
| persistent-copy-recovery-action.test.mjs | stopped-copy preview/apply、sidecar、uncertain result 和 ready backend 保护 | 14/14/0/0 | 独立 Node 门禁 | C |
| persistent-first-run.test.mjs | V2 first native site 两步确认、取消和空站点 bootstrap | 3/3/0/0 | 独立 Node 门禁 | C |
| persistent-machine-transfer-action.test.mjs | machine/return import-export、Heartbeat/Quick Ping/Syslog/MR/AC scope 隔离 | 15/15/0/0 | 独立 Node 门禁 | C |
| persistent-peer-descriptor-save.test.mjs | descriptor file choice、exclusive/bounded save、drift/cancel | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-sftp-delete.test.mjs | SFTP 单文件删除、SSH endpoint、no-body proof | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-sftp-directory.test.mjs | SFTP 目录创建、endpoint 和确认 | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-sftp-download.test.mjs | SFTP save、local route、原子写、overwrite/corrupt payload 拒绝 | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-sftp-rename.test.mjs | SFTP no-clobber rename、endpoint 和确认 | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-sftp-upload.test.mjs | SFTP binary upload、selected file/target、response hash | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-shell-scope.test.mjs | persistent shell frame、native capture lock、uncertain/recovery fence | 6/6/0/0 | 独立 Node 门禁 | C |
| persistent-terminal-snapshot.test.mjs | owner-bound terminal snapshot、local txt、无输入/输出 fetch | 1/1/0/0 | 独立 Node 门禁 | C |
| persistent-trackside-ap-export-action.test.mjs | Trackside AP workbook native destination、owner/cancel/outside 防写 | 2/2/0/0 | 独立 Node 门禁 | C |
| static-product-entry.test.mjs | Static-only V2 entry、阻止 TEST/legacy composition | 2/2/0/0 | 独立 Node 门禁 | C |
| v2-product-build.test.mjs | 独立 V2 bundle、portable/NSIS identity/target contracts | 3/1/2/0 | 独立 Node 门禁；需要安装 esbuild | C，失败是缺依赖 |
| v2-product-packaging.test.mjs | Node/Corepack/pnpm、短路径、lock/hash、prepared bundle、NSIS 元数据 | 11/9/2/0 | 独立 Node 门禁；Windows packaging | C，失败是 Linux cmd.exe/路径 |

### 5.1 26 个测试当前有效性

- 每个文件都 import 同名当前实现、V2 Product/Catalog 主模块或当前 build/package 模块；没有只 import 已删除模块的孤儿测试。
- persistent-catalog-launch.test.mjs 仍由当前 entry.ts、persistent-catalog-entry.ts、switch-batch.ts、credential dialog 和多个 action 类型间接保护，不能按 legacy 字符串删除。
- integer-runtime 组保护 V2 整数 ID 和隔离运行时，不是 V1 旧 Quick Ping 运行时；Quick Ping/Heartbeat/Syslog 是 V2 历史/协议/运行时接管链路的一部分。
- SFTP、machine transfer、copy recovery、config export、Static import/export 都是 V2 native operator workflow 的边界保护。
- 26 个测试均有 2026-12-21 至 2026-12-28 的 Git 提交记录，属于活跃资产。

## 6. Tests 生命周期矩阵

| 测试资产群 | 第一轮数量口径 | 本轮生命周期 | 处理 |
|---|---:|---|---|
| tests/ 当前 Python test_*.py | 797 个非历史测试 | C：V2 生产、架构、API、数据库和回归保护 | 保留 |
| tests/ 历史 V1/V2 解析、迁移、协议测试 | 22 个 | C：历史接管/转换/一致性保护 | 保留 |
| tests/support 中 legacy/frozen support | 8 个 | C：历史 fixture/golden 支撑 | 保留 |
| tests/ fixtures、golden、conftest、其他 Python/support | 其余第一轮口径 | C：当前测试输入与辅助 | 保留 |
| desktop_renderer 测试资产 | 410 个 | C：V2 Renderer/视觉/手工验收；文档引用的手工 helper 不删除 | 保留 |
| desktop_electron tests/*.test.ts | 54 个 | C：Vitest 正式 Electron 契约 | 保留 |
| desktop_electron scripts/*.test.mjs | 27 个，含已收集的 dev-runtime.test.mjs | C：V2 Node 契约；其中 26 个存在入口缺口 | 保留并补独立门禁 |
| 其他第一轮归入 1,415 的测试辅助资产 | 第一轮已计入 | C 或按第一轮报告的历史兼容结论保留 | 不重复审计 |

第一轮 A-G 结论没有被本轮推翻；本轮唯一新增的操作性结论是：26 个 node:test 文件应从“未接入入口”改为“B 类测试入口迁移”，不是 D 类失效资产。

## 7. CI 与 V2 正式测试覆盖缺口

当前 apps/desktop_electron/vitest.config.ts 只有：

~~~ts
include: ['tests/**/*.test.ts', 'scripts/dev-runtime.test.mjs']
~~~

因此 pnpm exec vitest run 和 GitHub Actions electron job（engineering-hardening.yml:221-226）只运行 TypeScript tests 与 dev-runtime.test.mjs。26 个 node:test 文件全部未被正式 Electron job 收集。

CI runner 是 windows-latest 且会安装 Electron、esbuild、pnpm 和 Python 依赖，因此本地 Linux 的失败不能替代 Windows CI 结果。缺口是“没有命令调用这些测试”，不是“Windows 无法运行这些测试”。

建议的最小修复顺序：

1. 保留 node:test 语义，不把 26 个文件改写成 Vitest。
2. 在 Electron job 增加一个独立步骤，显式执行 26 个文件；或增加 test:node-contracts package script。
3. 保留 dev-runtime.test.mjs 在 Vitest，因为它使用 describe/it/vi。
4. 在 Windows CI 记录 skipped/failed 的真实结果，特别是 integer-runtime-contract、v2-product-build、v2-product-packaging。
5. 只有完整 Windows 结果稳定后，才决定是否把某些平台专属子测试改为 CI 条件矩阵；不能删除断言。

## 8. A 类安全清理名单

空集。

没有建议删除以下任何文件：

- 26 个 Node tests；
- persistent-catalog-launch.mjs 及其声明文件；
- main/index.ts、entry.ts 或默认 build/package 脚本；
- 21 个历史转换、读取、迁移、对账、验证脚本；
- tests 中的历史协议、历史数据库和 V1/V2 一致性测试；
- check_v2_frozen_bundle_profiles.py。

## 9. B 类修复/迁移建议

### B-01：默认 Electron 入口显式转为 V2

证据：entry.ts 无参数走 legacy；package.json 的 dev/start/build/prepare 默认无 V2 flag。建议由 ROG 决定正式入口策略，至少避免“无参数=V1 运行时”作为 V2 默认行为。完成后再重跑 main/index.ts 相关 tests 和 package smoke。

### B-02：将 26 个 node:test 纳入独立正式门禁

不要修改测试语义。建议新增明确的 test:node-contracts 命令或 CI step，执行下列 POSIX 诊断命令的等价 Windows 版本：

~~~bash
cd apps/desktop_electron
find scripts -maxdepth 1 -name '*.test.mjs' ! -name 'dev-runtime.test.mjs' -print0 | xargs -0 node --test
~~~

Windows PowerShell 等价命令：

~~~powershell
$tests = Get-ChildItem scripts\*.test.mjs | Where-Object { $_.Name -ne 'dev-runtime.test.mjs' }
node --test $tests.FullName
~~~

现阶段只建议加入 CI，不在本轮修改 package.json 或 workflow。

### B-03：默认 package/build profile 明确化

package.mjs 无参数 rendererProfile=v1，build.mjs 无参数构建 generic entry。应将默认命令重命名为显式 legacy compatibility 或改成 V2 正式 profile；迁移完成前保留现有工具和 tests，禁止直接删除。

### B-04：冻结 bundle 检查脚本定责

scripts/dev/check_v2_frozen_bundle_profiles.py 依赖冻结包基线。ROG 需确认冻结基线仍为 release/regression contract；若不再需要，应先更新文档、CI、调用说明和替代验证，再形成单文件删除批次。

## 10. 验证命令与结果

本轮实际执行的形式：

~~~bash
node --test apps/desktop_electron/scripts/<each-of-26-test-files>.test.mjs
~~~

结果：171 tests、151 pass、16 fail、4 skipped。

失败证据：

- integer-runtime-contract.test.mjs：12 项被 Linux 的 canonical local Windows TEST path 前置校验截断；不能据此判断断言过期。
- v2-product-build.test.mjs：2 项因当前工作区无 node_modules/esbuild。
- v2-product-packaging.test.mjs：2 项因 Linux 没有 Windows cmd.exe，及 Node executable 与 Windows cmd.exe 预期不同。
- Quick Ping/Syslog 的 3 项真实 Windows launcher 测试和 1 项 Heartbeat 测试按非 Windows 条件跳过。

验证边界：

- 没有安装依赖；
- 没有运行真实生产数据；
- 没有执行默认 Electron legacy runtime；
- 没有删除或修改任何业务代码；
- git diff --check 应在提交前执行。

## 11. 交付结论

本轮没有删除文件，也不创建生产代码 PR。建议提交内容仅为本增量审计报告及必要的分类/入口说明。下一轮只有在 ROG 确认默认 V2 入口、完成 Windows Node gate 并提供替代断言映射后，才重新评估 B/D 项；不得以“未纳入当前 Vitest”或“文件名含 V1/legacy”作为删除依据。
