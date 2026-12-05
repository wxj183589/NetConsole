# 组织结构数据模型

## 权威关系

```mermaid
flowchart LR
  N[rail_infra_node\n稳定 node_uid] --> L[rail_infra_node_layout\n父子层级/显示名/排序]
  N --> NP[rail_infra_node_project]
  P[rail_infra_project] --> NP
  N --> DL[rail_infra_device_link]
  D[devices\n稳定 device_uuid] --> DL
  D --> DP[rail_infra_device_project\n建设阶段/调试]
  P --> DP
  N --> AS[rail_infra_ac_service]
  D --> AS
  T[rail_infra_train] --> TM[rail_infra_train_mr]
  D --> TM
  N -. 当前节点属性 .-> S[rail_infra_relation_state\n节点扩展属性/删除墓碑]
  N --> H[rail_infra_relation_history]
  H --> A[rail_infra_relation_audit]
```

## 不变量

1. 设备、节点、项目和列车继续使用原稳定 UUID/ID。
2. 多建设阶段不是设备主表单值，而是 `device_uuid + project_id` 关系属性。
3. `commissioning_stage`、`engineering_status` 分别表示建设阶段、参与调试，组织结构不写入 `collect_enabled`。
4. `devices.work_scope_status` 继续作为是否参与设备数据采集的既有业务契约，不在组织结构写入时改义或复制。
5. 节点删除为可审计的生命周期终止：当前节点和基础资料主记录物理删除，关系历史、审计与删除墓碑保留稳定身份快照。
6. AP 资源入口是查询投影，不是新的 `rail_infra_node`，不会产生重复 AP 资产。
7. “车辆段”和“停车场”是两个组织分类投影，不是可重复创建的工程节点；分类数量分别由 `node_type=depot`、`node_type=parking_yard` 的当前节点动态计算。
8. 普通站间区间由共享 `interval_uid` 聚合两个方向段；特殊区域不进入普通站间区间分类。

## 节点生命周期状态

`rail_infra_relation_state(relation_type='organization_node')` 保存：

- `construction_stage`
- `debugging_status`
- `remark`
- `lifecycle_state=active|deleted`
- `merged_into`

写操作同步追加 `rail_infra_relation_history` 和 `rail_infra_relation_audit`，并由 `base_data_revision` 完成并发冲突检测。

schema v5 重建 `trg_rail_history_protect_rail_infra_node`：只有同一事务已经写入合法 `deleted` 墓碑时，才允许删除带历史的当前节点行。该例外不删除历史，也不允许绕过依赖预检。
