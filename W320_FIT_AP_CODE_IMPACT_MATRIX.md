# W320｜FIT-AP 独立化代码影响矩阵

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。本文件只做代码影响分析，不修改生产代码、Schema 或数据库。

## 1. 结论

当前主线已经有独立的 FIT-AP 业务消费者（发现、资源、光衰、历史和 Renderer），但 Static 身份仍混在 `devices`：`devices.kind='fit_ap'`、`fit_ap_ac.fit_ap_id -> devices.device_id`。因此“业务入口已分离”不等于“数据库实体已独立”。W319 的独立 `fit_aps` 设计会影响身份解析、跨库引用、任务目标、历史索引和所有使用 `device_id` 表达 AP 的调用链。

状态：**PARTIAL / NOT IMPLEMENTED（独立实体）**。

## 2. 实际调用链与影响

| 模块 | 当前实现证据 | 目标实现 | 修改影响 | 风险 |
|---|---|---|---|---|
| Static schema | `src/netconsole/repositories/v2_integer_foundation.py` 的 `devices`、`fit_ap_ac`、`fit_ap_segments` | `devices` 不含 `fit_ap`；新增 `fit_aps`、`ac_devices`、AP 子资源表 | 公共 Schema、初始化、读写 Repository 全部变化 | P0；必须由 ROG 决策 |
| Static writer | `register_device/save_device/enroll_fit_ap` 在 `v2_integer_foundation.py` | 普通设备 writer 与 AP writer 分开；AP writer 只能接收 AC 无线盘点结果 | API、测试、种子数据、删除保护 | P0；误写普通设备表会复活双重身份 |
| AP discovery | `backend/v2_persistent_fit_ap_discovery.py` | 解析后调用 AP identity resolver，输出独立 `fit_ap_id` 或 `UNCONFIRMED` | 发现幂等、冲突、AC 归属变更 | P0/P1 |
| AP resources | `backend/v2_persistent_fit_ap_resources.py` | `fit_aps` + `ac_devices` 关联；查询目标域必须显式为 FIT_AP | 路由参数和跨库查询 | P1 |
| Optical | `backend/v2_persistent_fit_ap_optical.py` | 光衰 scope 由 `fit_ap_id`、`ac_id`、`site_id`、证据绑定 | request/model、current/facts/history | P1 |
| FIT-AP target | `repositories/v2_persistent_fit_ap_target.py` | `IntegerFitApRequest.fit_ap_id` 解析到 AP 独立表，不再 join `devices` | 任务目标、权限/范围验证 | P1 |
| Dynamic current | `fit_ap_optical_current`、`fit_ap_resource_current` 使用 `fit_ap_id` 但约束指向旧域 | current 的 AP FK/实体域改为独立 AP | 失败保护、迁移-free 重建 | P0/P1 |
| Facts | `fit_ap_resource_facts` 通过 `ac_id/address_id` 和 `fit_ap_id` 语义保存事实 | Facts 必须保留 AP entity kind + ID + receipt | parser 输出与事实校验 | P1 |
| Tasks | 任务 payload/target 使用 `fit_ap_id`，但部分验证仍依赖 `devices` | 任务目标增加 `entity_kind='fit_ap'` 或专属 AP target | 旧任务兼容边界、恢复 | P0/P1 |
| History | AP history/connection history 路由已存在，部分 join 仍以旧 `devices` 语义 | 历史索引保存 AP 身份域和不可变 receipt | 回放、换机、退役后读取 | P1 |
| Raw receipt | AC 输出由 discovery/collector 产生，receipt 与 task/session/generation 绑定 | Raw metadata 明确 AP observation，解析失败也保留 | 证据与重放 | P1 |
| Product API | `catalog/devices`、`fit-ap-resources`、`fit-ap-optical`、point metadata 并存 | 普通 devices API 禁止 AP CRUD；AC wireless API 承担 AP 写入 | 权限、错误码、路由契约 | P0/P1 |
| Renderer | `V2IntegerDeviceManagementView.vue` 仅过滤 `item.kind !== 'fit_ap'` | AP 不应来自普通目录；AC wireless 页面使用独立集合 | UI 过滤不能替代后端边界 | P1 |
| Collection catalog | `v2_persistent_catalog.py` 向多个资源服务传递共享 `collection_scheduler` | 复用统一生命周期，但 target/domain 需独立 | 公共契约交 ROG | P1 |

## 3. 关键调用链

当前实际链路（静态证据，未等同于运行通过）：

```text
AcControllersView / AP resource views
  -> v2FitApResources / v2FitApOpticalScope / v2AcResourceBatch
  -> /api/v2/integer/catalog/fit-ap-*
  -> v2_persistent_fit_ap_resources.py / v2_persistent_fit_ap_optical.py
  -> v2_persistent_fit_ap_target.py + fit_ap_ac + devices
  -> shared collection_scheduler / owner path
  -> fit_ap_* current/facts + Raw/History consumers
```

发现链：

```text
AC wireless discovery Product route
  -> v2_persistent_fit_ap_discovery.py
  -> read/register discovered AP through devices + fit_ap_ac
  -> assignment/MAC periods and AP resource current
```

这证明了当前业务消费者存在，但没有证明独立 `fit_aps` 已实现，也没有证明 Windows/Electron 执行闭环。

## 4. 迁移边界

### 必须由 ROG 决策的公共契约

1. 四库中实体引用是否统一采用 `(entity_kind, entity_id)`，或为 FIT-AP 建立专属列/表。
2. Tasks 的恢复、generation、owner target 是否允许新增 FIT_AP 目标域。
3. Raw receipt、Facts、Current、History 的跨库校验字段。
4. Static schema 的新版本号和初始化顺序。
5. AC 归属变化与 AP replacement 的事务边界。

### 可独立准备的业务消费者工作

1. 梳理普通设备 API 的 AP 拒绝用例。
2. 将 Renderer 的“过滤 AP”验收改成“普通 API 不返回 AP + AC wireless API 返回 AP”的产品契约测试候选。
3. 为发现冲突、同 IP、同名和未知身份补充测试设计。
4. 记录所有历史 API 对 `fit_ap_id` 的域含义，等待公共 Schema 决策后接入。

## 5. 禁止的伪迁移

- 不能继续在 `devices` 中新增 `fit_ap` 字段或仅改枚举名。
- 不能只删除 Renderer 的 AP 行来声称实体隔离。
- 不能把 `device_id` 重命名为 `fit_ap_id` 而保持同一表/同一序列。
- 不能以 IP、名称或 APID 单独推断换机和身份继承。
- 不能把旧 `devices` 兼容层包装成新的 FIT-AP API。
