# 正线车站 AP 工程归属

## 职责边界

正线车站工作区在“轨道交通 / 组织结构”维护 FIT-AP 的工程归属，同时只读展示其物理接入事实。设备管理、AC 管理和轨旁 AP 运行投影继续拥有设备档案、FIT-AP Current、LLDP、在线状态及交换机端口，不因工程归属编辑而改变。

同一 AP 在设备视图和区间视图中是同一个 AP Identity 实体的不同投影，不创建重复 AP 记录。未确认身份、缺少精确交换机证据或没有正式工程归属的 AP 保持“身份未确认”或“未归属”，不根据名称、MAC 片段、站名或端口文本猜测。

```mermaid
flowchart LR
    S["车站正式节点\nstation_uid"] --> A["AP 工程归属\nrail_infra_ap_assignment"]
    I["AP Identity\nentity_id"] --> A
    D["设备与 LLDP\n交换机 UUID / 物理端口"] --> W["正线车站工作区"]
    A --> W
    F["FIT-AP Current\n名称 / MAC / 在线"] --> W
```

## 当前关系模型

`rail_infra_ap_assignment` 是当前有效工程归属投影，主键为稳定 `ap_identity_entity_id`。每个 AP Identity 同时最多存在一条主要工程归属：

| 字段 | 含义 |
| --- | --- |
| `station_uid` | 正式正线车站节点，不使用站名作关系键 |
| `direction` | `up`、`down`、`not_applicable` |
| `section_uid` | 当前车站可选的正式区间或区域节点 |
| `area_type` | `section` 或已配置的存车线、出入线、折返线、渡线、站后折返线、环线、侧线及其他区域 |
| `updated_by / updated_at` | 当前投影的维护者和更新时间 |

“未归属”表示不存在当前关系，不在当前投影中保存 `area_type=unspecified` 占位行。解除归属时删除当前投影，但在 `rail_infra_relation_history` 写入 `terminate` 事件，并在 `rail_infra_relation_audit` 保留请求与结果；历史数据不物理删除。旧库若已有 `area_type=unspecified` 占位行，读取时按未归属处理，下一次明确解除操作会清理该当前投影并保留审计事件。

物理接入关系不写入此表。交换机 UUID 和接口名称仍来自设备、LLDP 与轨旁 AP 业务投影，因此修改工程归属不会修改 AP 的上联交换机或物理端口。

## 组合和筛选规则

车站工作区先取得该车站正式关联的交换机 UUID，再读取轨旁 AP 业务页，仅接纳：

- `switch_device_uuid` 精确属于当前车站交换机集合；
- `lldp_match_status=MATCHED`；
- 匹配来源是 `LLDP_MAC` 或 `LLDP_SWITCH_INTERFACE`；
- 存在稳定 `ap_identity_entity_id`。

同一 Identity 去重后按交换机名称、物理接口自然顺序、AP 名称排序。接口排序兼容 `GE`、`GigabitEthernet`、`XGE`、`Ten-GigabitEthernet` 等带数字层级的名称；未知端口单独保留，不伪造端口号。

## 方向和区间

- 小里程到大里程为上行，大里程到小里程为下行。
- 正线区间必须选择上行或下行；正式区间有方向角色时必须匹配。
- 特殊工程区域方向固定为“不适用”。
- 区间只能选择当前目标车站已启用且不是旧 AP 派生的正式记录。
- 缺少里程或方向配置时页面明确提示，不依据站点编号或名称自动生成区间。

## 动态工程区域

工作区不再生成固定四类区域。区域存在性来自正式工程配置，AP 数量只用于统计：

- `direction_role=increasing/decreasing` 的正式主线区间分别生成上行、下行入口；
- 车站 `track_facilities` 声明实际存在的特殊设施；
- 正式区间 `engineering_area_type` 声明该区间属于主线或某类特殊区域；
- 未配置的区域不进入组织树、统计、筛选和归属编辑器；
- 已配置但没有 AP 的区域继续显示空状态；
- AP 名称、端口、在线状态和 AP 数量均不能推断区域存在性。

车站设施已声明但尚无正式区域区间时，页面显示空区域，但 AP 归属保存失败关闭；用户必须先补齐正式区间，系统不会生成占位区间。

## 物理归属边界

正线车站设备视图只接纳车站正式交换机及其精确 LLDP 下挂 FIT-AP。AC 只物理归属 COCC/BOCC；`rail_infra_ac_service` 表达 AC 服务车站关系，不会让 AC 进入车站物理树或产生重复设备记录。组织结构已移除全局 AP 资源视图，完整 AP 资源管理继续由轨旁 AP 业务承担。

## 双线地图

线路和车站逻辑地图共用 `RailDualTrackMap`。正式中心里程与相邻站稳定区间完整时显示正式双线拓扑；资料不完整时只按已确认工程排序显示站序示意，部分正式区间使用实线、待确认关系使用虚线。示意关系不生成 `interval_uid`，不参与 AP 工程归属保存。下行线固定在上且箭头从右向左，上行线固定在下且箭头从左向右；排序字段不完整或冲突时显示站序待确认，不按 API 返回顺序或 AP 名称猜测。

正线车站区间视图以当前车站为中间锚点，展示相邻车站或线路端点。上下行共享同一 `interval_uid` 的双向区间才能绘制正式 AP 分布。图内小里程在左、大里程在右，两条轨道共用横向滚动和按公里标排序的节点位置；节点间距为可读性留白，里程以节点标签为准。

AP 的工程所属车站取自正式归属关系，可能与同一区间的其他 AP 不同。每条轨道在归属变化处划分边界，在线状态使用独立标记。里程通过稳定 AP Identity 关联到有效的基础 AP 记录。缺少有效公里标、方向、工程归属或区间的 AP 可从未上图清单打开详情。特殊工程区域也保留详情入口。

## API 与并发

- `GET /api/rail-transit/infrastructure/stations/{station_uid}/workspace` 可传 `include_interval_aps=true`，返回相邻正式区间的 AP 投影，保留原车站设备和区域统计口径。
- `POST /api/rail-transit/infrastructure/ap-assignments/preview`
- `POST /api/rail-transit/infrastructure/ap-assignments/apply`

写入使用客户端持有的 `base_data_revision` 和 `BEGIN IMMEDIATE` 事务。revision 变化、车站或区间不存在、方向不匹配、AP Identity 未确认时失败关闭。批量请求先预览，再由用户明确确认；合法项和失败项分别返回。保存成功后刷新工作区、组织树和当前详情。

## Schema 兼容

轨交基础设施 schema v6 以加法迁移创建当前投影表、索引和 revision 触发器，不修改 AP Identity、设备 UUID、FIT-AP Current、LLDP 或轨旁 AP 主数据。迁移通过现有数据库维护链执行，并在事务内检查外键和完整性。生产数据升级仍受数据库维护和备份门禁约束，普通页面 GET 不触发迁移或写入。

## 编辑与自动候选

组织结构工作区从同一车站正式区间和 AP Identity 台账生成可选项。批量编辑保留空草稿，只有明确设置或解除才提交。修改预览展示每台 AP 的原值及目标值。写入前重新检查当前车站的交换机和精确 LLDP 证据，既有 revision 和事务继续负责并发及审计。

当前没有正式区间时，编辑器显示需补充的工程资料。未归属 AP 只有在实际公里标、前缀、既有确认身份和唯一正式闭合区间共同成立时才生成工程归属候选。候选仅用于预填，写入仍需预览和明确确认。

车站综合视图展示工程和设备统计，设备视图按交换机和端口展示台账，区间视图复用 AP 布点设计 CAD。三个视图消费同一工作区快照和发布点位关联数据。

[901 起正线 AP 盘点与验收](../reports/1.5.22/ORGANIZATION_AP_LINE_901_ACCEPTANCE.md)
