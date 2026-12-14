# 05 Storage Registry 缺口分析

## Gate 结果

执行：

```powershell
python -m scripts.architecture.check_storage_registry
```

结果：`[FAIL] storage-registry: 15 finding(s), 0 waived`。

## Findings 分类

### 运行时存储，优先补登记

| 源码 | 触发内容 |
| --- | --- |
| `src/netconsole/core/storage/lldp_incidents.py:10` | `device_lldp_incidents` |
| `src/netconsole/repositories/ground_probe_facts.py:23` | `store_identity`、同文件的 `ingested_segment`、`minute_fact` |

这些不是单纯的字符串或维护脚本：它们创建或使用实际运行库中的表，必须补充 store 路径、table rule、authority、producer、consumer、lifecycle owner、rebuildability 和备份策略。

### Ground Repository 中未闭合的表声明

静态 `CREATE TABLE` 与 registry table names 对照还发现：

```text
ground_unattended_ac_basic_controls
ground_unattended_ac_deltas
ground_unattended_heartbeat_config
ground_unattended_heartbeat_inventory_state
ground_unattended_position_reconciliations
ground_unattended_run_sessions
ground_unattended_runs_v17
ground_unattended_syslog_position_states
```

其中部分可能只用于迁移、兼容或临时重建，但当前未能从 registry 精确判断。按照 `UNKNOWN_PROTECT` 原则，应先登记为明确的 migration/compatibility/operational class，而不是假设可删除。

### 维护脚本和启发式命中

以下 13 个命中来自 `scripts/maintenance`，有的只是 inline `sqlite3.connect` 或历史 preview/restore 工具：

```text
audit_rail_engineering_baseline.py:28       devices.db
build_release_site_schema.py:53             devices.db
confirm_rail_ap_intervals.py:105            sqlite3.connect
convert_site_legacy_fields.py:33             operation_archive
preview_hangde_ap_design.py:129             sqlite3.connect
preview_rail_node_alias_recovery.py:16      sqlite3.connect
preview_rail_section_recovery.py:194        sqlite3.connect
rebuild_legacy_optical.py:116               sqlite3.connect
rebuild_site_facts.py:25                    sqlite3.connect
reconcile_candidate_optical.py:90           sqlite3.connect
restore_single_site.py:104                  db/devices.db
stage_rail_engineering.py:100               devices.db
verify_restored_site.py:47                  db/devices.db
```

它们不能直接与运行时缺口同等处理：应逐个确认目标是已注册 `devices.db` 的受控 staging/candidate、独立迁移库，还是实际未登记 store；若只是 guard 误报，应增加明确的 registry evidence/waiver，而不是关闭整个检查器。

## 推荐收口顺序

1. 先登记 `ground_probe_facts` 和 LLDP incidents 的真实运行表。
2. 为 Ground 兼容/迁移表增加 `owner=compatibility migration`、`lifecycle=protected until migration retirement` 等明确规则。
3. 逐个复核 13 个 maintenance 命中，保留有效 guard；对合法的独立 staging 写入增加路径/owner 声明。
4. 将 registry checker 从字符串启发式逐步升级为显式 store/table declaration，保留 fail-closed。
5. 重新运行 checker，并把 0 findings 作为存储架构变更的前置 Gate。

本轮只报告缺口，不修改 registry 或源码。

