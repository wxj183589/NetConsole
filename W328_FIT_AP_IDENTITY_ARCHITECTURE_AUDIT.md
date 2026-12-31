# W328-02｜FIT-AP 身份架构复核

状态：**FAIL**（当前主线未满足独立实体实施要求）

## 1. 方案比较

| 方案 | 身份所有权 | 当前实现状态 | 裁决 |
|---|---|---|---|
| Dot D20：`entity_registry` | 若作为实体登记/签发表，会与业务实体和未来 CONTROL 权威重叠；当前仓库没有可核对的 D20 `entity_registry` 实体实现 | 设计输入，非当前生产表 | 不作为唯一身份权威 |
| CW W326：`managed_devices` + `fit_aps` | 实体物理分表清晰，但早期建议允许 FIT-AP 独立 ID 空间；不能满足 B215 的“局点内共用整数签发空间”要求 | 仅在 W314/W319 设计 worktree 中存在，未进入 `nc-v2` | 实体分表原则保留；独立自增签发被取代 |
| ROG B215/B216：`resource_identities` + `devices` + `fit_ap_devices` | 单一 `resource_id/resource_class` 签发，普通设备/AP 物理分表，类别不可变；B216补充高水位、writer claim、epoch、REBIND | 仅在指定候选 `3ace...` 的 PROPOSED 文档中出现，当前主线无生产实现 | **唯一推荐方向** |

## 2. 当前正式主线事实

当前 `origin/nc-v2=9d2...` 仍使用：

```sql
CREATE TABLE devices (
  device_id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('switch','ac','fit_ap','mr','other')),
  ...
);

CREATE TABLE fit_ap_ac (
  fit_ap_id INTEGER PRIMARY KEY REFERENCES devices(device_id),
  ac_id INTEGER NOT NULL REFERENCES devices(device_id),
  CHECK(fit_ap_id <> ac_id)
);
```

证据：`src/netconsole/repositories/v2_integer_foundation.py:1375-1410`。

普通设备 Repository 仍接受 FIT-AP：

- `v2_integer_foundation.py:2527` `register_device`
- `v2_integer_foundation.py:2557-2573` `save_device` 的允许 kind 含 `fit_ap`
- `v2_integer_foundation.py:2739-2756` `enroll_fit_ap`

附属表仍把 `fit_ap_id` 解释为 `devices.device_id`：

- `fit_ap_point_metadata`
- `fit_ap_optical_current` / periods
- `fit_ap_resource_current` / facts
- `fit_ap_segments`
- assignment/controller/MAC period tables

当前源代码没有 `resource_identities`、`fit_ap_devices` 或独立签发头/anchor。

## 3. 唯一推荐模型

### 3.1 身份签发

采用 B215 的单一局点谱系签发权威：

```text
resource_identities(resource_id, resource_class)
  resource_class ∈ {DEVICE, FIT_AP}
```

要求：

- 设备和 FIT-AP 共用同一整数空间；不能各自自增、奇偶分配或按来源生成。
- `resource_class` 不可变；错类引用、重复类别登记、双表同号、孤儿登记必须在 Static 提交边界拒绝。
- `resource_identities` 不保存名称、IP、位置、AC 归属或业务状态；它不是普通设备/AP 镜像。
- ID 只有在 Static 发布见证后才可对外作为可操作实体返回；预留但未发布的号段允许烧号，不能回收复用。

### 3.2 物理实体分表

- `devices`：只保存普通设备，允许 `switch/ac/mr/other`，禁止 `fit_ap`。
- `fit_ap_devices`：只保存 FIT-AP；`resource_id` 是其主键/外键，AC 归属、APID、MAC、序列号、位置和 identity state 是 AP 业务属性。
- AC 仍是 `devices` 中的普通 `ac` 实体。
- `entity_registry` 若未来保留，只能做 typed reference/index，不拥有 ID，不复制实体属性，不参与合并决策。

### 3.3 AC 从属和代次

- FIT-AP 必须指向有效 `devices.kind='ac'`。
- 开放 AC 归属必须最多一条；改 AC 关闭旧归属、开启新归属，使用 assignment/controller generation，不把它解释成 IP 租约周期。
- AP 缺行、离线或采集失败不关闭归属、不退役实体。
- 显式换机签发新的 FIT_AP ID，只允许继承已批准物理位置，不继承旧 Task、Current 或事实。

### 3.4 四库 typed reference

所有跨库引用必须携带：

```text
entity_kind = DEVICE | FIT_AP
entity_id   = resource_id
site/lineage
task/session/generation/launch
```

不能用裸整数猜测普通设备和 FIT-AP；Raw receipt、Tasks、Facts、Current、History 必须核对 `entity_kind`、归属代次和原始证据。

## 4. 方案职责边界

| 层 | 唯一职责 |
|---|---|
| `resource_identities` | 统一整数签发、类别不变、预留/烧号/发布见证 |
| `devices` | 普通设备实体和 AC 业务属性 |
| `fit_ap_devices` | FIT-AP 实体及 AC 从属、AP identity state、位置/替换属性 |
| `entity_registry`（可选） | 跨库 typed reference 与存在性核验，不得成为第二签发权威 |
| Static | 实体、归属、位置、替换和 intent→ID 的权威 |
| Tasks | typed target、writer/launch、Session/Source/Generation 和生命周期 |
| Raw | 不可变原始 payload/envelope、receipt 和来源 |
| Dynamic | 仅已核证身份下的最新有效投影 |
| History | 原观察、未决原因、归属代次、Raw/receipt 回放 |

## 5. 迁移边界与旧模型残留

当前旧模型残留不是可忽略的命名问题：

1. 普通设备注册/保存接口仍可生成 FIT-AP kind。
2. `fit_ap_ac` 与附属表的 FK 仍依赖 `devices.device_id`。
3. Product API 的 FIT-AP 语义化入口存在，但数据库类型边界没有被 Schema 强制。
4. Tasks/Session/Raw/Facts/Current/History 需要从裸 `fit_ap_id` 迁移为 typed resource reference。
5. 旧 `devices.kind='fit_ap'` 在新 Schema 切换前不能继续扩展；不应通过兼容层把它伪装成新模型。

## 6. 实施前验收门禁

状态：**BLOCKED**，未满足以下条件前不得进入 FIT-AP Schema 实施：

- `resource_identities` 单写者和高水位规则实现并有 DDL/索引验证；
- `devices` / `fit_ap_devices` 物理分表，普通设备表拒绝 `fit_ap`；
- 类别不可变、同号错类、孤儿、双根和跨站点引用有负例测试；
- Writer claim、epoch fencing、同根接管、跨根 REBIND 有 Windows 故障注入；
- AC wireless Product API 与普通设备 API 明确拒绝/允许边界；
- 四库和 Raw receipt 全部使用 typed reference；
- Product、Electron、Windows 逐层执行，不以 Schema/Unit 代替产品证据。
