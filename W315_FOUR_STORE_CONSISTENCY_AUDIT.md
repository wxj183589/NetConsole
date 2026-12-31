# W315｜四库跨业务一致性审计

## 1. 基线和判定口径

- 起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；完成前远端回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。对 `9d2b..4e326` 的 FIT-AP/Syslog/车辆/离线 MESH 增量已做影响复核。
- 范围：Static、Dynamic、Tasks、History 及 `raw/` 的职责、身份传播、写入顺序、失败保护和删除语义。
- 不重复 W313 的统一采集调用链审计；本文只抽取跨库一致性结论。
- 本轮没有执行 Product、Electron、Windows、现场或真实 Golden 运行。

状态：`PARTIAL`。V2 已有四库和 Raw-first 写入骨架，但 FIT-AP 当前身份结构、跨文件引用校验和实际闭环证据仍不完整。

## 2. 当前职责核对

| 域 | 当前代码/文档证据 | 审计结论 |
|---|---|---|
| Static | `src/netconsole/repositories/v2_integer_foundation.py`；`docs/storage/README.md` | 保存组织、设备、地址、端口、AC/FIT-AP 关系和站点静态资料；职责基本清晰 |
| Dynamic | `v2_integer_foundation.py` 的 Current/Facts DDL；FIT-AP optical/resource tables | 保存最近有效观测；部分资源以 JSON/AC-address 组织，AP身份需要加强 |
| Tasks | `src/netconsole/backend/v2_persistent_catalog_tasks.py`、`v2_persistent_collection_admission.py` 及 runtime modules | Task/Session/Generation/父子任务和停止/恢复证据骨架存在 |
| History | `src/netconsole/backend/v2_persistent_*` History readers、`docs/storage/HISTORY_STORAGE_V2.md` | 历史查询/原始定位能力存在，当前主线全域回放未重验 |
| Raw | `src/netconsole/core/v2_collection_engine.py`、各 runtime receipt/sink | Raw-first 原则和 receipt 绑定代码存在；实际文件句柄/异常退出未本轮验证 |

## 3. 关键一致性规则

### 3.1 身份

跨库至少复用 `(site_id, domain_identity, task_id, session_id, generation_id)`。普通设备、AC、FIT-AP、MR、交换机和轨旁资源不能靠名称/IP合并。按 W314 目标模型，FIT-AP 的 `fit_ap_id` 应与普通 `device_id` 分离；当前主线仍是 `devices.kind='fit_ap'`，属于 P0/P1 设计差异。

### 3.2 证据顺序

```text
Task admission
  → Raw receipt reservation/write/close
  → parser/facts
  → guarded Current publication
  → immutable History/index
```

解析失败、取消、未知、排空未确认时：Raw 尽量保留；Current 不能被无效结果覆盖；History 可以记录失败/状态事件，但不能伪造成功事实。

### 3.3 跨库事务

四个 SQLite 文件不能提供一个天然的跨文件 ACID 事务。当前代码使用 Catalog/writer 范围、receipt、manifest、备份和回读校验来减少风险；这不是跨库事务的替代证明。公共契约需要把“跨库写入提交点”和“恢复时可重放步骤”写清楚。

## 4. 当前实现和缺口

| 检查项 | 证据 | 结论 |
|---|---|---|
| Static/Dynamic/Tasks/History 文件独立 | `docs/storage/README.md`、`PersistentIntegerSite`/catalog writer | `CODE VERIFIED` |
| Task/Session/Generation 绑定 | `v2_product_runtime_*`、`v2_persistent_collection_admission.py` | `CODE VERIFIED`；未执行当前主线 Product |
| Raw receipt 与任务绑定 | `v2_collection_engine.py`、各 runtime raw readers | `CODE VERIFIED`；端到端未验证 |
| Facts 失败保留 Raw | runtime/parser/facts 代码存在；W313 亦记录 | `PARTIAL`，缺当前运行证据 |
| Current 保护 | 多个 runtime 有 terminal proof/旧值保护 | `PARTIAL`，未覆盖所有十类业务 |
| History 可回放 Raw | 局部路由和 raw download 存在 | `PARTIAL`，跨域连续性未证 |
| FIT-AP 统一独立身份 | 当前 `devices`+`fit_ap_ac` | `NOT IMPLEMENTED`（按本轮目标） |
| 退役后历史仍可读 | 软退役/历史路由设计存在 | `CODE VERIFIED`；Windows/实际库未验证 |
| 跨库 FK | SQLite 文件分离 | `NOT APPLICABLE`；需应用级校验 |
| 四库失败恢复 | recovery 代码和历史专项存在 | `PARTIAL`；本轮未重放 |

## 5. 按故障场景的预期

| 场景 | Tasks | Raw | Facts/Current | History | 资源 |
|---|---|---|---|---|---|
| 设备离线/超时 | 失败或超时，保留身份 | 已写入则保留 receipt | 不覆盖上一有效 Current | 记录失败证据（若契约要求） | socket/进程释放 |
| Raw 写失败 | 失败，不能标成功 | 缺失或不完整，必须显式 | 不发布 Facts/Current | 不生成完整成功历史 | writer 可恢复 |
| Facts 解析失败 | terminal parse failure | Raw 可下载 | Current 保持上一有效值 | 标记 parse failure | parser/任务收口 |
| SQLite 锁冲突 | 失败/重试，不能重复派发 | 已收 Raw 不丢 | 不覆盖 Current | 可重放但不重复事实 | lock 释放 |
| 单源失败、其他继续 | 父任务部分失败 | 成功源保留各自 Raw | 成功源发布，失败源不覆盖 | 逐源记录 | 其他源不误停 |
| 全局停止/排空未确认 | stop/drain 状态准确 | 已收证据保留 | 不把未确认写成成功/停止 | 记录生命周期事件 | 所有 owner 释放或显式未确认 |
| 设备退役/换机 | 不删历史 Task | Raw 保留 | 新设备不能写旧 Current | 旧/新 ID 可分别回放 | 无级联误删 |

## 6. 四库风险登记

### P0/P1

1. **P1：FIT-AP 身份混用。** `devices.kind='fit_ap'` 与 `fit_ap_ac` 仍允许普通设备模型承载 AP。
2. **P1：跨库无统一可执行一致性协议。** 代码有局部 writer/receipt，但最终提交/恢复/重放规则尚未形成独立公共契约。
3. **P1：FIT-AP 资源 facts 以 `ac_id/address_id/resources_json` 为主。** 需要明确每个 AP 资源是否必须显式保存 `fit_ap_id`，避免 JSON 内身份不可索引。
4. **P1：当前主线 Product/Electron/Windows 全闭环未重跑。** 不能以历史测试表替代当前主线证据。

### 非阻断

- Static/Current/History 的部分历史索引和 assignment period 是有业务价值的，但要避免演化成 DHCP 地址生命周期模型。
- 文档仍同时包含新四库说明和历史/迁移模型；新库初始化时必须明确适用版本。

## 7. 建议的核验任务（交给 ROG）

1. 冻结独立 `fit_aps` Schema，并定义普通设备/AC/AP API 边界。
2. 为每种 FIT-AP Facts 记录增加可查询的 `fit_ap_id` 绑定（如公共契约允许）。
3. 设计跨库 `receipt -> Facts -> Current/History` 对账命令/测试。
4. 为 parse failure、Raw failure、writer crash、冷启动恢复各建 Product 级回归。
5. 在 `D:\NetConsoleData-dev-v2` 的隔离新库上执行，不触碰现有数据根。

## 8. 增量回读结论

`9d2b..4e326` 新增了 FIT-AP 跨设备地址回放测试、当前 MAC 身份核验、Syslog H3C 年份/hostname/历史事实保留、轨旁地址代次保护、离线 MESH 重试停止和车辆角色窗口代码。它们增强了 `CODE/TEST` 证据，但没有建立独立 `fit_aps` Static 实体，也没有提供当前 SHA 的 Product/Electron/Windows 四库执行证据；本审计的结构性缺口不变。

