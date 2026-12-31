# D20-PRE-01｜FIT-AP 身份架构独立裁决

状态：**推荐方案 PASS（设计裁决）；生产实现 NOT IMPLEMENTED；D20 Product NOT VERIFIED。** 本次只读核证，不执行 DDL、数据库初始化、现场采集或历史迁移。

## 固定证据

- GitHub nc-v2 实际读取：`cc3063967381ad9603ef76c0c6391deb5fa0f115`。相对于 D13 固定修复 `4e326890e7ac56a7f28178f9f6d227afa01e189b`，仅增加 tests/test_v2_product_close_failure.py 111 行，未改变本审计涉及生产 DDL。
- CW W314–W318：`2567dab5b56ea22057e2e671db7f268cc8844db9`；W319–W324：`6dd4423722c6bed8072df85cca43562eaee1deca`。独立核对 W319 的 identity/schema/constraints/ER、W320 Repository/API、W321 四库/跨库规则、W322 重建边界、W323 UI/API、W324 负向验收。源文档字节见本轮输入证据索引。
- D17–D19：`d86cf8040734bf9f3c228eec638491f8c60eccb3`。本轮只使用其脱敏证据与既有 Golden，不重新扫描原始数据。

## 唯一推荐：A，局点内跨设备实体统一整数登记

普通设备、FIT-AP **物理分表**，通过 Static 的一个仅登记 identity/class、不存业务字段或地址的 entity_registry 统一分配正整数。这里“全局”指同一正式局点数据库所有 AC/普通设备/FIT-AP 的同一身份分配域；不同局点/不同独立安装数据根允许相同数字，必须由受验证的 root/site 范围隔离。不是分布式全网 ID，不扩大多机架构。

| 方案 | 一致性与代价 | 裁决 |
|---|---|---|
| A. 单一 entity_registry | 同一局点 device_id 与 fit_ap_id 不碰撞；复用当前跨库正整数量级和 source generation 校验；类型仍显式，物理业务表分离；必须有注册/实体原子创建与注册不变量检查 | **唯一推荐** |
| B. typed target 且独立编号 | 如所有跨库、Raw receipt、wire、JSON member、索引、source binding、恢复与消费者都使用 (site,kind,id)，理论上可正确；但当前通用 admission/history 与若干来源绑定不含类型，需整体改变复合键、数值比较、证据格式、全部契约。单机阶段额外风险和修改面更大 | 不采用为编号架构；保留 typed target 作为 A 的 API/Repository 校验方式 |
| C. 两张表各自 INTEGER PK，自由使用裸整数 | 同一新库可出现 AC=1/AP=1；无类型的 Task/History/Raw target=1 无法唯一反查，甚至当前光衰会拒绝合法 AC/AP 对；仅依靠名称/IP/操作类型或 SQL JOIN 猜测域不安全 | **拒绝** |

不是将 AP 重新放回 devices.kind。registry 永远不是设备管理读模型；普通 devices（可沿用名称）不能出现 fit_ap kind；AC 是普通实体的受约束子型（同一个 device_id 即 ac_id），AP 从唯一 AC 子型关系进入。采用 A+B 的**类型校验**不等于同时维护两套身份。

### 为什么 W319 独立序列需修正

W319_FINAL_SCHEMA 中 devices/fit_aps 都为独自 AUTOINCREMENT，W321 则要求 entity_kind 以弥补重号；W320 又要求所有 AP 消费显式域。方向正确（实体分离），但编号规则与当前源语义冲突。源代码证据均固定 cc306396：

- src/netconsole/repositories/v2_integer_foundation.py:1375–1398 普通表仍含 fit_ap，fit_ap_ac 两端均引用 devices，且 CHECK(fit_ap_id <> ac_id)。1407–1410 区间也指向 devices；1439–1447 source_device_bindings 当前无实体域。
- 同文件 297–339 admission/history 的 device_id/address_id/role 仅正整数，无 target_kind；619–631 光衰 batch ac_id != device_id 且 batch member 按 device_id 唯一；1487–1494 通用 device_events 当前裸 device_id。
- src/netconsole/repositories/v2_persistent_fit_ap_target.py:12–34 IntegerFitApRequest 明确拒绝 AC/AP 同值，也拒绝相同 local_device_id；36–63 单次 Static 查询同时验证两端 kind、active、address role、source 当前 generation、binding。
- src/netconsole/core/v2_static_snapshot_validation.py:994 同样拒绝 fit_ap_id == ac_id。
- src/netconsole/core/v2_integer_identity.py:4–24 正整数上界为 SQLite 2^63-1，JS 安全数值 2^53-1，超界必须规范十进制字符串；不能借字符串、UUID、拼接 IP 替换 ID。

因此修改处应为：W319 的两份自增业务主键改成 registry 分配后的唯一 FK，W321 继续明确 entity_kind、site scope、证据和执行身份；W320/323 继续独立 API/Repository。不能仅替换表名或仅修改 Renderer。

## 推荐契约（伪 DDL/非执行；最终命名由 ROG）

```mermaid
erDiagram
  ENTITY_REGISTRY ||--o| DEVICES : device_id
  ENTITY_REGISTRY ||--o| FIT_APS : fit_ap_id
  DEVICES ||--o| AC_DEVICES : same_id
  AC_DEVICES ||--o{ FIT_APS : verified_owner
  FIT_APS ||--o{ AP_ASSIGNMENTS : evidence
  FIT_APS ||--o{ AP_RADIOS : owns
  AP_RADIOS ||--o{ AP_WLANS : owns
```

- entity_registry(entity_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK >0, entity_class CHECK managed_device/fit_ap, UNIQUE(entity_id,entity_class))。不保存名称、IP、凭据、状态、组织；禁止普通 API 对 registry 做业务查询。正数、非复用、类型不可改、记录不可物理删除。禁止外部指定 ID 或回收历史号；数据库恢复仍验证分配器/高水位。
- devices(device_id PK，常量 entity_class=managed_device，kind 只包含普通类型，复合 FK 到 registry)；fit_aps(fit_ap_id PK，常量 entity_class=fit_ap，ac_id FK 至 ac_devices，复合 FK 到 registry)。registry 每行恰对应一张实体表的一行；类型 FK 约束排他性，**反向恰一**由同一 Static 写事务及校验器保证，任一子表写失败则整个登记回滚。
- ac_devices(ac_id PK=devices.device_id, kind='ac' 的复合 FK 或等价事务强制)。不能建立独立 AC 编号。当前 AP 必须归属已确认在役 AC。AC 退役与 AP 注册/改派使用同一 Static 事务保护，避免检查与写入竞争。AC 非空与 AC 在役分别验证。
- Radio/WLAN 是子资源，不是普通设备：radio_id/wlan_id 拥有明确独立资源域及 FK 链，写目标携带 site,fit_ap_id,radio_id（必要时 wlan_id）并验证整条链。若通用任务以子资源作为 target，必须显式 typed resource locator，不借用设备 registry 的裸整数；只有 ROG 明确将其提升为独立采集主体后才重新决定登记域。radio_index、WLAN key 的真实稳定性 UNKNOWN；编号/SSID 不能永久认定同一硬件。
- AC/AP 归属变更只有原始证据+复核后才能修改 current owner，保存不可变历史关系/版本。原归属不能用新 AC 回写；未发现/失败不自动退役。新硬件新号，位置继承需独立观察。软退役不删除 registry、历史、Raw；历史读取不依赖当前在役。
- APID 为 AC 范围观察属性；MAC/SN 是身份核验证据而非全局主键，冲突留 AMBIGUOUS/UNCONFIRMED。IP 只保留该次 AC 观测；不新建 DHCP 机制或地址周期专项，不凭 IP、名称、当前归属推断历史。AP 定义的必填地址不成立（D17 两线既有 AP 无管理地址/source binding）。
- 普通地址 role 仍使用已有实际 PRIMARY/BACKUP 证据，备用可缺省。光衰旧 admission 依赖 address_id+role；新 AP 实体若需要直接可达端点，ROG 应明确 AP 专属 typed endpoint/owner、如何绑定 Raw 和 target，以及 AC 中介采集无独立 AP endpoint 时允许的空值。不能伪造地址或借 AC 的地址充当 AP 地址。W321 的通用元组按操作区分 AC 采集者与 AP 被观测者。

## 当前实现与数据支持边界

杭9 117 普通/683 AP（3 AC，子数 0/189/494）；杭10 76 普通/950 AP（3 AC，子数 0/0/950）；合计 193 普通、6 AC（包含在 193 中）、1633 AP。已核证的关系足以设计和对账两套独立实体，不代表新库导入或 AC 实际采集成功。两线 AP 无核证区段/组织、AP 管理地址与 source bindings；不得填造。9001（未知用途）一个 AP 无 AC 关系，不能凭空注册到某 AC；SYSLOG RAW_ONLY 五个 NULL 是现有合法站点级约束，不能计作孤儿。详见 D17 数据报告和本轮 D18/D19 矩阵。

D18 证明历史匹配状态和现有设备身份不能机械合并；D19 现有 G0 19/G1 21 可验证 parser、关联、证据、身份冲突，但没有 G2，未提供完整 AC 原始命令或 RFC5424 真实输入，不可宣称其覆盖新 schema 的实际 Product。

## ROG 必须冻结的公共契约

1. 唯一 identity registry 的局点范围、名称及分配/不复用规则；各独立 root/site 边界；正整数 wire 编解码不变。
2. 明确 AC collector 与 AP subject 的不同，Radio/WLAN 资源域、source local ID 与 generation 的唯一性；正式 API 中 type 是验证字段不是第二套 identity。
3. 逐操作确定 task/session/source/generation/address/role/subject nullable 规则（尤其 site SYSLOG 与 AC 间接采集）；跨库声明验证/恢复/证据绑定；不得把全部 AP 事实强行视为独立 AP target。
4. 批量盘点和 Current 的权威归属及发布时机、AC/AP 退役和改派版本、冲突记录与保留历史。
5. 新库/版本策略、既有数据保护、正式初始化 Product 入口与原子发布；本轮无授权执行重建、迁移或改 Schema。

**结论：只推荐 A。** W314–W324 的实体分离、从属、负向测试保留；独立数字序列与裸引用组合明确否决。ROG 才能实施和验收本契约。
