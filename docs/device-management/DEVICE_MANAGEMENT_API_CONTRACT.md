# 设备管理 API 契约

现有 `/api/device-management/devices`、CRUD、分组、连接测试、导入导出和详情分区接口保持兼容。

`GET /api/device-management/devices/{device_uuid}/overview` 提供 `engineering_context`。字段包括 `affiliation_status`、`line_name`、`node_uid`、`node_type`、`node_code`、`node_name`、`role`、`project_names`、`construction_stages`、`debugging_statuses` 和 `service_stations`。该对象是组织结构关系的只读投影，不接受写入，并提供按稳定节点 UID 跳转组织结构的入口。

设备列表 DTO 新增 `engineering_affiliation` 展示字段。查询服务无法读取基础设施时返回 `未关联轨道交通基础设施` 或详情中的 `unavailable` 状态，不能阻断设备资产接口。

普通设备写入请求保留旧工程字段以兼容旧客户端和旧数据库。Phase 2 页面不提交这些字段，也不提供建设阶段、参与调试或站点关系的维护操作。新的建设阶段和参与调试只由组织结构写入 `rail_infra_device_project`；设备管理不写回重复字段。参与收集继续遵守原有采集契约，不能与参与调试合并。
