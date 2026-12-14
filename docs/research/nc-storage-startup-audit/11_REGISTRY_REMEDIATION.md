# Phase C｜11 Registry Remediation

状态：`PASS`

## 结论

Phase C 开始时，存储架构检查器报告 15 个未解释项：13 个维护/预览脚本的数据库访问，以及 Ground Probe Facts、LLDP incident 两组运行时表。完成本轮最小注册后：

```text
python -m scripts.architecture.check_storage_registry
[PASS] storage-registry: 0 finding(s), 0 waived
```

本轮没有通过 waiver 隐藏问题，也没有把维护脚本误归为普通运行时业务代码。

## 注册内容

### 显式源码声明

`config/storage_registry.yaml` 新增 `source_declarations`，按源码职责登记：

- `MIGRATION_TOOL`：隔离 candidate 的 schema、恢复、重建、转换、校验脚本；
- `READ_ONLY_DATA_GATEWAY`：只读预览/恢复核验脚本；
- `IN_MEMORY_ONLY`：`preview_hangde_ap_design.py` 的 SQLite memory URI，不产生持久数据库。

每条声明都必须给出原因、引用的存储 ID 和物理数据库名模式。检查器现在会验证源码存在、分类合法、存储 ID 有效，并按源码位置校验数据库名，避免“注册了源码但仍偷偷打开第二个数据库”的遗漏。

### 新增或补齐的存储归属

| 存储/表 | 归属 | 分类 |
| --- | --- | --- |
| `sites/{site_id}/files/rail_transit/ground_unattended/probe_facts_v2.sqlite` | `GroundProbeFactsRepository` | `store_identity`/`ingested_segment` 为 `OPERATIONAL_CURRENT`；`minute_fact` 为 `HISTORICAL_TREND` |
| `device_lldp_incidents`、`device_lldp_incident_actions` | `site.devices.current` | `OPERATIONAL_CURRENT` |
| Ground heartbeat/control/session/Syslog cursor 表 | `site.ground.index` | `OPERATIONAL_CURRENT` |
| Ground AC delta、position reconciliation 表 | `site.ground.index` | `HISTORICAL_RAW_FACT` |
| `ground_unattended_runs_v17` | `site.ground.index` | `UNKNOWN` + `UNKNOWN_PROTECT` |

`ground_unattended_ping_loss_intervals` 的既有 `UNKNOWN_PROTECT` 规则保留，没有因为本次检查而擅自认定其可以清理或重建。

## 检查器行为变化

- `source_declarations` 成为可验证的注册表语言，而不是注释约定；
- 明确忽略 literal SQLite memory URI，避免把纯内存 rehearsal 当成持久存储；
- 现有 Go、Electron、Python、direct SQL 扫描规则继续有效；
- 未修改业务数据、数据库 schema 或迁移入口。

## 证据与边界

- 使用的是源码静态检查和临时 registry 测试；
- 定向测试：`tests/architecture/test_storage_registry_language_guards.py`，7 passed；
- 未访问 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev`；
- `PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0/0`。
