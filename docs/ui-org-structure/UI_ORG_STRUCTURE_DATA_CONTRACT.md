# 组织结构数据契约

`GET /api/rail-transit/infrastructure` 读取现有关系，并按设备 UUID 投影管理 IP、采集型号及 `engineering_properties[]`。每项工程属性由 `project_id / project_name / construction_stage / debugging_status` 组成。前端用稳定节点 UID、设备 UUID 和项目 ID 关联；名称与 IP 仅用于展示和搜索。

站点、区间、轨旁 AP 和逐站规划的正式写入仍由基础资料 scope 快照与单事务保存拥有。列车与车载 MR 的工程归属、设备关系和历史由组织结构维护；既有 `vehicles` scope、列车/MR 查询接口和数据库字段作为兼容层保留，不再暴露为基础资料页面入口。组织关系和实时在线状态继续分离，不从分页、组织树缓存或运行状态拼接第二份草稿。

节点和设备归属编辑沿用现有工作流、快照 revision 和业务权限。工程属性批量请求使用 `property_project_ids` 指定关系，`construction_stage` 取 `phase_1 / phase_2 / phase_3 / other / unspecified`，`debugging_status` 取 `included / excluded / unspecified`。留空项目范围时更新该设备当前全部工程项目；设备没有工程项目时失败关闭。批量结果包含 `changes` 与 `failures`；结构性请求错误和 revision 冲突仍整体失败，单设备业务冲突逐项返回。

写入只修改 `rail_infra_device_project.commissioning_stage / engineering_status`。创建项目关系时，建设阶段可从项目阶段的精确数据字典映射初始化；无法识别时为 `unspecified`。旧 `devices.project_phase / work_scope_status` 原值不删除、不改义、不回写；它们仅作为兼容只读字段保留。`collect_enabled`、`statistics_enabled` 和现有参与收集消费者均不在本次写入范围。

已初始化组织中的站点重命名按 `node_uid` 同步 `rail_infra_node.official_name`，旧名称追加到 `rail_infra_node_name`。名称不是稳定关联键；设备、区间、规划、AP 和 MR 继续使用现有 UUID/ID 契约。建设阶段关系保持多对多。

每个设备—项目属性创建、修改或解除都写入 `rail_infra_relation_history` 的 `device_project` 事件，并同步当前关系状态；审计内容只保存稳定身份和变化属性。工程属性、关系历史和 revision 在同一 SQLite 事务中提交。

本轮未新增数据库表、破坏性迁移、删除入口、设备操作命令或数据根。既有删除预检、引用约束、事务回滚、写入守卫和 409 revision 冲突继续由原业务入口负责。

基础资料 Store 的普通启动、刷新和轮询不会调用列车、车载 MR 或关联运行状态接口。兼容接口不删除，Mesh、Online MR、AP 运行态、采集任务和后台 Worker 不修改。基础资料轨旁 AP 表只展示静态台账字段；旧 `build_phase` 与运行态 DTO 数据保留兼容读取，但不提供建设阶段或运行态字段的页面维护与展示。
