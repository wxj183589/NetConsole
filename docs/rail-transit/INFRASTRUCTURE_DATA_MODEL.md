# 基础设施数据模型

每个 Site 的 `devices.db` 保存该线路的工程实体及关联。设备资产继续引用同库 `device_uuid`。现有车站复用正式 `node_uid` 作为 `station_uid`，名称及编号可独立变化。新节点在创建时分配不可变 ID。

AP 设计关联通过 `rail_ap_design_association` 将稳定设计点位 ID 连接到 `ap_entities.ap_uuid`。同一时刻每台 FIT-AP 和每个设计点位各允许一条活动关联。设备交换机端口来自既有 LLDP 和 AP Identity 投影，正式工程归属引用独立方向区段，设计派生区间仍由发布工程几何生成。实际设备更换以活动关联 ID 和发布版本 ID 做并发校验，在同一事务替换关系并向两台设备写入审计事件。

```mermaid
erDiagram
    RAIL_INFRA_NODE ||--o{ RAIL_INFRA_NODE_NAME : aliases
    RAIL_INFRA_NODE ||--o{ RAIL_INFRA_NODE_PROJECT : participates
    RAIL_INFRA_PROJECT ||--o{ RAIL_INFRA_NODE_PROJECT : covers
    RAIL_INFRA_PROJECT ||--o{ RAIL_INFRA_DEVICE_PROJECT : includes
    RAIL_INFRA_NODE ||--o{ RAIL_INFRA_DEVICE_LINK : assigns
    RAIL_INFRA_NODE ||--o{ RAIL_INFRA_AC_SERVICE : served_by
    RAIL_INFRA_TRAIN ||--o{ RAIL_INFRA_TRAIN_MR : mounts
    RAIL_INFRA_NODE ||--o{ RAIL_INFRA_AP_ASSIGNMENT : owns
    AP_IDENTITY_ENTITIES ||--o| RAIL_INFRA_AP_ASSIGNMENT : assigned
    DEVICES ||--o{ RAIL_INFRA_DEVICE_LINK : references
    DEVICES ||--o{ RAIL_INFRA_DEVICE_PROJECT : references
    DEVICES ||--o{ RAIL_INFRA_AC_SERVICE : references
    DEVICES ||--o{ RAIL_INFRA_TRAIN_MR : references
```

| 表 | 主键与约束 |
| --- | --- |
| `rail_infra_node` | `node_uid`。类型区分主线车站、车辆段、停车场、COCC、BOCC。编号独立，正式名用于显示。 |
| `rail_infra_node_name` | `name_id`。按节点记录工程或历史名称、来源、生效和失效时间。 |
| `rail_infra_project` | `project_id`。阶段为项目属性。 |
| `rail_infra_node_project` | `(node_uid, project_id)`。同一站可加入多个项目。 |
| `rail_infra_device_project` | `(device_uuid, project_id)`。独立维护调试阶段、工程状态、采集和统计资格。 |
| `rail_infra_device_link` | `(node_uid, device_uuid)`。描述工程归属、角色及可选区间引用。 |
| `rail_infra_device_section` | `(device_uuid, section_uid)`。独立表达一个设备服务多个区间，安装位置和工程角色不覆盖物理节点归属。 |
| `rail_infra_ac_service` | `(ac_device_uuid, node_uid)`。AC 工程资产归属与服务站点各自维护。 |
| `rail_infra_train` | `train_uid`。线路内列车编号唯一且可更名。 |
| `rail_infra_train_mr` | `assignment_id`。同一列车端位与同一 MR 各自只有一个生效关联，结束时间保留历史。 |
| `rail_infra_ap_assignment` | `ap_identity_entity_id`。同一 AP Identity 同时最多一个主要工程归属；车站、方向、区间和区域类型独立保存，物理交换机与端口不写入。 |
| `rail_infra_relation_history` | `event_id`。关系生命周期事件、前后快照、生效时间、原因、操作者和 revision。 |
| `rail_infra_relation_audit` | `audit_id`。按局点记录 Application Service 请求审计，不删除历史业务证据。 |

端口接入、AP 工程点位和 FIT-AP Current 分别使用既有轨旁 AP、LLDP、AP Identity 和 AC 事实。没有经过确认的交换机归属、端口及 AP 身份时保留未配置或冲突状态。历史 MR 会话继续用写入时的设备和会话身份追溯。

## Phase 3 Schema 2

新增 `rail_infra_relation_state`，以不透明 relation_id 保存生命周期元数据，不替代正式关系事实。关系事件与请求审计同事务提交；复合 ID 使用 JSON 数组编码，MR 使用 assignment_id。物理安装节点与多区间服务范围独立。工程节点、项目和列车的变更，以及关系事实/历史，推进既有 base_data_revision。

迁移、时间和并发细则见 [写入契约](RELATIONSHIP_WRITE_CONTRACT.md) 与 [历史语义](RELATIONSHIP_HISTORY.md)。

## Schema 6：正线车站 AP 工程归属

Schema 6 以加法迁移新增 `rail_infra_ap_assignment` 当前投影。归属创建、更新和解除与关系历史、状态及请求审计在同一事务提交；解除只删除当前投影并写入 `terminate` 历史，不删除 AP、设备、LLDP、FIT-AP Current 或历史证据。详细规则见 [正线车站 AP 工程归属](STATION_AP_ENGINEERING_ASSIGNMENT.md)。

正式区间 DTO 增加兼容字段 `engineering_area_type`。旧数据缺失时只按 `mainline` 读取；`depot_connection` 兼容映射为出入线。特殊区域必须由正式车站设施或正式区间元数据声明，不依据 AP 记录反推。当前投影允许的区域枚举是加法扩展，稳定 AP Identity、设备 UUID 和现有关系主键均不改变。

### 站间区间共享身份

正线站间区间以 `interval_uid` 表示一个物理区间对象。它连接一对相邻正式车站；上行与下行 `SectionDTO` 是该对象内部的两个方向段，必须共享同一 `interval_uid`，且端点互为反向：

- 小里程端到大里程端为 `increasing`（上行）；
- 大里程端到小里程端为 `decreasing`（下行）；
- 小里程端车站的 `large_mileage_interval_uid` 与大里程端车站的 `small_mileage_interval_uid` 指向同一对象；
- 只有 `between_stations + mainline` 且两个方向关系完整的正式记录进入“站间区间”组织分类；
- 存车线、出入线、折返线等特殊区域保留自己的 `engineering_area_type`，不投影成普通站间区间。

自动生成预览只在正式节点 ID 和同一路径顺序可校验时生成共享身份。缺少正式区间资料时返回空集合或真实未配置状态，不创建名为“待配置”的工程对象。

## AC 物理归属与服务关系

AC 的物理归属使用 `rail_infra_device_link` 指向 COCC 或 BOCC。`rail_infra_ac_service` 只表达一个 AC 服务哪些车站，不改变设备物理归属。读取投影同时在控制中心节点返回去重后的服务站点列表，并在对应 AC 设备上返回相同服务关系；正线车站节点不会因服务关系包含 AC。
