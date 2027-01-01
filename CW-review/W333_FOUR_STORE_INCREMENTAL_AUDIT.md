# W333｜四库增量审查

## 基线

当前主线：`d6042340c5e1164765ee2ff3b2db423ce50831e4`。

本轮不重做 W313 的完整采集链审计，只核对主线新增的四库预检/恢复行为，以及 FIT-AP mixed identity 对四库引用的持续影响。

## 已进入主线的增量

### 1. 写入前四库只读身份预检

`bd42d6764a21394fa7e22b402b2a4fab4e62b523` 修改 `src/netconsole/backend/v2_product_runtime_admission.py`，在受管写入交接前读取 `static.sqlite3`、`dynamic.sqlite3`、`tasks.sqlite3`、`history.sqlite3` 的 `site_meta`，校验 site/domain/version，并拒绝 duplicate/mismatch。配套测试在 `tests/test_v2_runtime_metadata_write.py` 的 `test_writer_guard_preflights_four_stores_read_only`。

这证明了 **CODE** 和测试设计存在；本轮未执行 pytest，也没有 Product/Windows 写入证据，因此执行层级为 **NOT VERIFIED**。

### 2. AC 批次恢复保留原观测结果

`d6042340c5e1164765ee2ff3b2db423ce50831e4` 修改 `src/netconsole/backend/v2_product_ac_resource_batch.py`，在 `_retain_drained_failure` 路径中，只有 task/session、AC/address/role、`OBSERVED`、fact_count 和 receipt 同时匹配时才恢复为 `observed`，不重新派发；配套测试为 `tests/test_v2_ac_resource_batch_observed_recovery.py`。

这改善了 Tasks/Raw/Facts 之间的恢复证据连续性，但不是 FIT-AP 独立身份实现。

## 四库职责与当前风险

| Store | 当前实现证据 | 增量判断 |
|---|---|---|
| Static | `_STORES['static']` 在 `src/netconsole/repositories/v2_integer_foundation.py:1367-1466`；普通 `devices` 同时容纳 AC/FIT-AP | **PARTIAL**：版本/站点校验存在，但实体边界仍错误。 |
| Dynamic | `device_state` 在 `:1467-1473`，另有 FIT-AP resource/current 专表 | **PARTIAL**：Current 具备业务表，但 `fit_ap_id` 的根实体仍来自 `devices`/`fit_ap_ac`。 |
| Tasks | `tasks`、collection session/journal 在 `:1474-1485` 及 `v2_persistent_collection_tasks.py` | **PARTIAL**：task/session/raw locator/receipt 绑定较完整；任务执行主体与 FIT-AP 观测目标的类型合同仍未因 split 落地。 |
| History | `device_events` 及多个 collection history/facts 表在 `:1486` 以后 | **PARTIAL**：Raw receipt 与 task/session 有大量校验；跨库历史引用仍使用通用数字列，不能证明独立 AP 身份隔离。 |

## 关键发现

1. 四库文件级身份预检不是跨业务实体类型校验。`site_meta` 能防止错库/错站点/错版本，但不能阻止 `device_id=7` 在某一业务中被解释为普通设备、在另一业务中被解释为 FIT-AP。
2. `v2_persistent_fit_ap_resources.py` 使用 `fit_ap_resource_current`、`fit_ap_resource_facts` 和 `fit_ap_ac`，其中 `fit_ap_ac` 继续连接 `devices`；这使 AP 的业务表与 AP 的 Static 实体边界不一致。
3. AC 批次恢复新增了 exact identity 保留逻辑，是可复用的恢复证据，但其 `CollectionHistoryItem.device_id` 仍是通用设备身份，不是 split FIT-AP 类型引用。
4. 当前未发现新的数据库级跨 SQLite 外键；现有做法依赖应用级 `site_meta`、receipt、task/session、source/generation 约束。分表实施后必须补充 AP 类型/归属校验，而不是只加表。

## 状态

- 四库文件身份预检：**CODE VERIFIED / TEST NOT VERIFIED / PRODUCT NOT VERIFIED**。
- AC 恢复观测保留：**CODE VERIFIED / TEST NOT VERIFIED / PRODUCT NOT VERIFIED**。
- FIT-AP 四库独立实体接管：**NOT IMPLEMENTED**。
- 四库冷启动、重启冷读、异常回滚的 Windows/Product 证据：**NOT VERIFIED**。
