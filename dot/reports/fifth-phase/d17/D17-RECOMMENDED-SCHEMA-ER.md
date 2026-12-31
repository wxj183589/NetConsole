# D17｜推荐独立 FIT-AP 实体 Schema 与 ER（设计稿）

固定版本 `4e326890e7ac56a7f28178f9f6d227afa01e189b`；与 CW W314–W318 设计 SHA `2567dab5b56ea22057e2e671db7f268cc8844db9` 对照。**本文件 SQL 不执行、不建库、不改任何公共契约；必须由 ROG 冻结及实现。**

## 1. 身份方案：先解决 W314 的序列歧义

W314 明确说设备和 AP 独立序列空间，同时现有 Tasks/History、来源绑定及 Raw admission 使用正整数 `device_id`，未带实体类型（`v2_integer_foundation.py:297-339,619-631,1439-1448`）；当前 AP 业务校验还要求 `ac_id != fit_ap_id`。因此独立序列若从同数字起步可能产生相同数值，不是简单把旧表切成两张就可以安全运行。

**方案 A（优先推荐、公共契约待 ROG 审核）：** 每局点统一分配正整数 `entity_id`，不复用。普通设备和 AP 各用独立物理业务表，`entity_registry` 仅为无业务属性的 ID 注册和分配器，不属于普通设备表，不参与普通库存查询；AC 子型身份沿用其普通设备 ID，`acs.ac_id=device_id`，不制造第二套 AC ID。所有业务必须使用自己实体键；历史 DTO 中保留明确 `target_type`，过渡期旧数字路由不允许访问 AP 写操作。禁止用公共 registry 作为“全设备表”补回混合模型。

**方案 B：独立序列（若 ROG 决定严格遵循 W314）**：允许 `device_id=1` 与 `fit_ap_id=1` 同时存在时，所有跨域引用升级为 `(site_id, target_type, target_id)`，`ac_id != fit_ap_id` 的数值不等判断必须改为类型语义；全部 API、Raw receipts、source binding、Current/History、备份导入与 wire schema 统一升级，拒绝未标类型的传统 target。不能只修改 Static。无论 A/B 都不引入 V1 UUID 身份、地址或名称做 ID。下面只展示 A 推荐形状；禁止自行落地。

## 2. ER

```mermaid
erDiagram
    ENTITY_REGISTRY ||--o| MANAGED_DEVICES : "device_id"
    ENTITY_REGISTRY ||--o| FIT_APS : "fit_ap_id"
    MANAGED_DEVICES ||--o| ACS : "same ac_id/device_id"
    ACS ||--o{ FIT_APS : "current owner"
    FIT_APS ||--o{ FIT_AP_CONTROLLER_EVENTS : "immutable relationship evidence"
    FIT_APS ||--o{ FIT_AP_RADIOS : "radio resource"
    FIT_AP_RADIOS ||--o{ FIT_AP_WLANS : "WLAN resource"
    FIT_APS ||--o{ FIT_AP_SEGMENTS : "explicit verified placement"
    FIT_APS ||--o{ SOURCE_FIT_AP_BINDINGS : "typed local source"
```

实体 registry 每行必须且只能对应一种子实体是应用事务与一致性检查不变量；SQL composite FK 保证类型匹配，反向“每个登记行恰有一实体”须在事务提交前验收。仅以同一局点 ID 为数据库局部范围；跨数据根/局点证据还绑定 installation/root proof + site ID。

## 3. 核心草案（非执行 SQL）

```sql
-- SQLite STRICT, FK ON; table/column names final by ROG.
CREATE TABLE entity_registry(
 entity_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(entity_id>0),
 entity_class TEXT NOT NULL CHECK(entity_class IN ('managed_device','fit_ap')),
 UNIQUE(entity_id,entity_class)
) STRICT;
CREATE TABLE managed_devices(
 device_id INTEGER PRIMARY KEY CHECK(device_id>0),
 entity_class TEXT NOT NULL DEFAULT 'managed_device' CHECK(entity_class='managed_device'),
 kind TEXT NOT NULL CHECK(kind IN ('ac','switch','mr','other')),
 name TEXT NOT NULL CHECK(length(trim(name))>0),
 org_id INTEGER REFERENCES organizations(org_id) ON DELETE RESTRICT,
 retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
 FOREIGN KEY(device_id,entity_class) REFERENCES entity_registry(entity_id,entity_class) ON DELETE RESTRICT,
 UNIQUE(device_id,kind)
) STRICT;
CREATE TABLE acs(
 ac_id INTEGER PRIMARY KEY CHECK(ac_id>0),
 kind TEXT NOT NULL DEFAULT 'ac' CHECK(kind='ac'),
 FOREIGN KEY(ac_id,kind) REFERENCES managed_devices(device_id,kind) ON DELETE RESTRICT
) STRICT;
CREATE TABLE fit_aps(
 fit_ap_id INTEGER PRIMARY KEY CHECK(fit_ap_id>0),
 entity_class TEXT NOT NULL DEFAULT 'fit_ap' CHECK(entity_class='fit_ap'),
 ac_id INTEGER NOT NULL REFERENCES acs(ac_id) ON DELETE RESTRICT,
 name TEXT NOT NULL CHECK(length(trim(name))>0),
 org_id INTEGER REFERENCES organizations(org_id) ON DELETE RESTRICT,
 serial TEXT, chassis_mac TEXT,
 retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
 FOREIGN KEY(fit_ap_id,entity_class) REFERENCES entity_registry(entity_id,entity_class) ON DELETE RESTRICT
) STRICT;
CREATE INDEX fit_aps_by_owner ON fit_aps(ac_id,retired,fit_ap_id);
CREATE INDEX fit_aps_by_org ON fit_aps(org_id,retired,fit_ap_id);
CREATE TABLE fit_ap_radios(
 radio_id INTEGER PRIMARY KEY CHECK(radio_id>0),
 fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id) ON DELETE RESTRICT,
 radio_index INTEGER NOT NULL CHECK(radio_index>=0),
 retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
 UNIQUE(fit_ap_id,radio_index)
) STRICT;
CREATE TABLE fit_ap_wlans(
 wlan_id INTEGER PRIMARY KEY CHECK(wlan_id>0),
 radio_id INTEGER NOT NULL REFERENCES fit_ap_radios(radio_id) ON DELETE RESTRICT,
 wlan_key TEXT NOT NULL CHECK(length(trim(wlan_key))>0),
 retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
 UNIQUE(radio_id,wlan_key)
) STRICT;
CREATE TABLE fit_ap_segments(
 fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id) ON DELETE RESTRICT,
 segment_id INTEGER NOT NULL REFERENCES rail_segments(segment_id) ON DELETE RESTRICT,
 PRIMARY KEY(fit_ap_id,segment_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX fit_ap_segments_reverse ON fit_ap_segments(segment_id,fit_ap_id);
CREATE TABLE source_fit_ap_bindings(
 source_id INTEGER NOT NULL,
 generation_id INTEGER NOT NULL,
 local_fit_ap_id INTEGER NOT NULL CHECK(local_fit_ap_id>0),
 fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id) ON DELETE RESTRICT,
 PRIMARY KEY(source_id,generation_id,local_fit_ap_id),
 FOREIGN KEY(source_id,generation_id)
 REFERENCES source_generations(source_id,generation_id) ON DELETE RESTRICT
) STRICT, WITHOUT ROWID;
CREATE INDEX source_fit_ap_binding_target ON source_fit_ap_bindings(fit_ap_id);
CREATE TABLE fit_ap_controller_events(
 event_id INTEGER PRIMARY KEY CHECK(event_id>0),
 fit_ap_id INTEGER NOT NULL REFERENCES fit_aps(fit_ap_id) ON DELETE RESTRICT,
 assignment_revision INTEGER NOT NULL CHECK(assignment_revision>0),
 old_ac_id INTEGER REFERENCES acs(ac_id) ON DELETE RESTRICT,
 new_ac_id INTEGER NOT NULL REFERENCES acs(ac_id) ON DELETE RESTRICT,
 observed_at_ns INTEGER NOT NULL CHECK(observed_at_ns>0),
 evidence_sha256 TEXT NOT NULL CHECK(length(evidence_sha256)=64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'),
 UNIQUE(fit_ap_id,assignment_revision)
) STRICT;
```

### DDL / 应用不变量补齐

- `fit_aps.ac_id NOT NULL` 只能绑定已核证、当前活动的 AC。FK 确保 AC subtype，不确保 `retired=0`；需双侧 trigger 或同一事务写入和复核，AP 登记/重新启用/改派时拒绝退役 AC；AC 退役时拒绝仍有活动子 AP；AP 改派 compare-and-swap expected AC + latest assignment revision，原 owner/event 全部保留。名义上“非空 FK”不等于在役 AC。
- 普通设备/AC/AP/Radio/WLAN 软退役；保守设计全部历史相关父项 ON DELETE RESTRICT，禁止业务 API 物理删除、级联删除。W314 的定义级联策略必须证明无历史引用、无任务 Raw、无已发布快照才可讨论，独立维护授权另议。Radio/WLAN key 可能在硬件/资源更换后复用，需 ROG 冻结是否是位置槽位或永久业务实体，不能用同索引覆盖前任历史。
- 名称不是身份。W314 `UNIQUE(ac_id,name)` 无条件唯一与退役后的同名换机冲突；现有两个静态快照无同 AC 重名，不足以证明协议永远唯一。默认不设名字/序列/MAC/IP 唯一身份；若业务另确认活跃显示名唯一，使用只针对有效行的 partial unique index，允许退役历史同名。保持重复/冲突为诊断状态，不自动合并。
- 独立 FIT-AP 配套 source binding、placement、metadata、光衰接口、Radio/WLAN 全部必须检查现有 `REFERENCES devices(device_id)` 及快照导出约束。普通 `management_addresses/device_metadata/ports` 不应让 FIT-AP 覆盖普通实体。若专用端点必须能收藏可授权管理目标属性，则用独立 typed AP endpoint 表，但字段和入库规则由 ROG 决定；本轮**不研究 DHCP/IP 变化/地址周期**，禁止在 Static 用 IP 识别 AP。
- 现场 AC 资料缺失或候选无法匹配不得生成假 AC。类似9001这类旧数据应只读保留，UNKNOWN 候选和原始证据明确隔离，不能进入活动 AP 关系或证明真实采集。
- 物理位置、拓扑、组织可为 NULL；杭9/杭10已有1633个 AP 目前无可核证组织/区段映射，初始化不填造。现有 segment 多对多关系需显式证据；不能凭当前名称/IP 推断。
- `acs.ac_id` 必须与 AC 业务设备 ID 同一值，除非另行批准一套明确映射和所有消费者迁移。当前 wire 正整数范围仍由 `require_id/encode_id` 约束；新增表必须保持相同边界。
- 所有 DDL 名称是提案，四库公共契约版本、原 schema v3、正式构建、运行入口均不更改；此处未执行任何 DDL、未生成数据库文件。
