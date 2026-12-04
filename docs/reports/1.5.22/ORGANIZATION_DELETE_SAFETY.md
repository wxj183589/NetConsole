# 组织节点删除与合并审计

## 删除状态

| 状态 | 含义 | UI 处理 |
| --- | --- | --- |
| `CAN_DELETE` | 没有当前依赖 | 二次确认后物理删除当前节点，历史审计保留 |
| `REQUIRES_MERGE` | 有设备、站点字段、下级节点、项目或 AC 服务关系 | 显示实际名称与数量，支持调整设备归属或选择同类型目标节点 |
| `BLOCKED` | 未知外键、身份冲突或线路端点保护 | 禁止删除和绕过，要求先处理来源 |

## 预检内容

- 下级组织；
- `rail_infra_device_link` 工程关联设备；
- `devices.station_id` 的 `device_station_field` 引用（展示实际设备名、档案入口和调整归属入口）；
- 建设项目；
- AC 服务关系；
- SQLite 外键清单中未登记的未知引用来源。

## 事务保证

- 请求必须携带最新 `base_data_revision` 和显式确认；
- 冲突、未知引用和依赖未解除均返回 HTTP 409；
- 不提供强制删除；
- 合并迁移设备关系、节点项目、AC 服务关系和下级节点；
- 合并同步迁移正式 `station_id`、设备站点字段、轨旁 AP/规划和区间端点引用；
- 删除或合并先写 `lifecycle_state=deleted` 墓碑和 `merged_into`，再物理删除当前 `ap_extension_points` 站点主记录与 `rail_infra_node`；
- `rail_infra_relation_history`、`rail_infra_relation_audit` 和墓碑中的稳定 UUID 快照永久保留；
- schema v5 的保护触发器只允许存在有效删除墓碑的节点越过历史保护，直接 SQL 删除仍会被 `RELATION_HISTORY_PROTECTED` 阻止。

车辆段和停车场不再按类型硬编码禁止删除，使用同一预检引擎。

## 真实开发库只读审计

`D:\NetConsoleData-dev\sites\hzdt-09\db\devices.db` 的目标案例：

- 节点：`车辆段`，来源值 `922-车辆段`；
- 稳定节点 UID：`660b7cba-f280-5cbf-bf3a-22a6c796ba5c`；
- `station_id`：`station:7ebcc5a88838`；
- 预检：`REQUIRES_MERGE`；
- 引用来源：`device_station_field`；
- 引用设备：`922-车辆段`；
- 设备 UUID：`53b2e961-46e7-49c1-b5a7-a446dd59fcbc`。

单库 candidate 验证将该设备调整到 `昌达车辆段` 后，重新预检得到 `CAN_DELETE`，随后物理删除源站点主记录；candidate `PRAGMA integrity_check=ok`，原开发库文件 SHA-256 前后不变。未修改生产数据和真实开发 Authority。
