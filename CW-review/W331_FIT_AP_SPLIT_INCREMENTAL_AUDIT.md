# W331｜FIT-AP 独立分表增量审查

## 当前主线

当前 `nc-v2` `9d2b3510358de1e63dd688dca97a763170a42bbb` 没有 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans` 或 `FIT_AP_SPLIT_SITE_VERSION`。生产模型仍是：

```text
devices(device_id, kind includes fit_ap)
  ├─ fit_ap_ac(fit_ap_id -> devices.device_id)
  ├─ fit_ap_segments(fit_ap_id -> devices.device_id)
  └─ fit_ap_* Current/Facts/History rows using bare fit_ap_id
```

证据：

- `src/netconsole/repositories/v2_integer_foundation.py:1375-1398`
- `src/netconsole/repositories/v2_integer_foundation.py:1139-1166,1228-1253`
- `src/netconsole/repositories/v2_integer_catalog.py:261-293,500-576`
- `src/netconsole/backend/v2_persistent_catalog.py:213-245,278-302`

## PR #163 的 split foundation

`src/netconsole/repositories/v2_fit_ap_static_schema.py:10-58` 的候选方案满足目标边界的最小实体形状：

- `fit_ap_devices.fit_ap_id` 独立整数主键。
- `ac_id/ac_kind` 复合引用普通 `devices` 中的 AC。
- `fit_ap_radios`、`fit_ap_wlans` 以 `fit_ap_id` 为父键。
- 通过触发器保护 active AC、不可变身份和退役而非删除。
- `split_fit_ap_static_schema()` 从旧 Static DDL 生成 fresh split schema。

这部分是 `CODE CANDIDATE`，不是主线生产能力。

## 代码级影响

| 消费者 | 当前引用 | split 现状 | 风险 |
| --- | --- | --- | --- |
| Static snapshot validation | `devices.kind`、`fit_ap_ac` | 仍为旧记录格式 | split snapshot 无完整解析/写回契约 |
| IntegerCatalog | `devices` + `fit_ap_ac` | A203 增加独立读 Repository，但普通主路径未全面替换 | 同一 Product 可能按两个模型读 |
| FIT-AP discovery | `devices`、地址表、`fit_ap_ac` | 无 split discovery writer | AC 盘点不能写入独立实体 |
| Optical | `fit_ap_id` + `devices.kind` + `fit_ap_ac` | split DDL 没有对应完整 optical consumer | 光衰可能只读目录可见，不能采集/回写 |
| AC resource Facts/Current | 主要按 `ac_id/address_id` | PR subject 表补了 AP target，但不覆盖现有 resource tables | 执行主体与 AP 观测对象仍可能丢失 |
| Tasks/History | 当前通用 `device_id`，PR 增加 split subject | 没有跨库 FK 到 Static | 同数字不同实体需要应用级校验 |
| Radio/WLAN | 旧代码未见独立子资源闭环 | 只有 `fit_ap_radios`/`fit_ap_wlans` DDL | 无完整 Product/API/Current/History 消费 |
| 普通设备 CRUD/导入 | 接受 `fit_ap` | A203 只验证 read/archive exclusion | 写入口与 batch/import 全面封闭尚未证明 |

## 关键边界风险

### P0-FITAP-01：fresh split 与现有业务消费者不闭合

`_serve_split_catalog()` 只挂载普通设备读和可选 FIT-AP 读；`_verify_built_site()` 对 split schema 跳过 collector capability checks。现有 collector、snapshot、machine transfer、optical、discovery 代码仍使用旧 `fit_ap_ac`/`devices.kind` 查询。合入后若允许 split site 进入完整 Product，会出现“目录可以读、业务不能执行”的半接管状态。

### P0-FITAP-02：任务/历史身份只有字段标记，没有跨库核证

PR 的 `collection_fit_ap_subjects`（`v2_integer_foundation.py:3044-3074`）固定 `entity_kind='FIT_AP'`，保存 `fit_ap_id`、`ac_id` 和 History 的 `raw_receipt_sha256`，这是有价值的最小 typed reference。但它无法在 SQLite 文件之间建立外键；测试也没有证明 subject 的 AP/AC 在 Static split 表中存在且从属关系一致。必须在应用写入和冷读时核对 Static 快照/版本/归属。

### P1-FITAP-03：子资源只有 DDL

`fit_ap_radios` 与 `fit_ap_wlans` 目前没有对应的生产 Repository、API、Renderer、Current/History 证据。不能以表存在替代业务接管。

## 合入前最小门槛

1. 所有默认 fresh V2 初始化路径明确选择 split schema，或明确把 split 站点隔离为未启用实验 profile。
2. 普通设备 CRUD、导入、归档、批量退役对 FIT-AP 负向拒绝。
3. AC wireless discovery 成为 FIT-AP 唯一写入口，并能幂等写入 `fit_ap_devices`。
4. optical、AC resource、MESH/History、Raw receipt 和冷读全部采用 typed FIT-AP reference。
5. Radio/WLAN 子资源至少有明确的 API/Repository 消费边界；若本阶段不实施，应在 Product 中保持不可见且不宣称完整接管。
6. 执行 Product 入口测试；Windows split first-run 不能保持 skip 而无替代证据。

