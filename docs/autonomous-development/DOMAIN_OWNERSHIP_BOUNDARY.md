# 字段归属与现有消费者

| 字段或关系 | 当前读取、写入入口 | 权威域及改造 |
| --- | --- | --- |
| 管理 IP、MAC、设备型号、协议 | DeviceArchiveListView 与 DeviceArchiveMaintenanceDialog 的 basic 分组 | 设备档案保留 |
| station、project_phase、engineering_affiliation | 设备档案表列、筛选、右侧详情，devices 保存 station 与 project_phase | 轨道交通集中维护。工程 Tab 与批量编辑也须收口 |
| line_uid、station_uid、section_uid、construction_project_uid | 共享维护弹窗 relationships 分组，InfrastructureWorkbench 的车站设备视图 | 轨交按稳定 UID 绑定。保留组织结构现有维护入口 |
| site、mileage、direction | ac_fit_ap_resources 兼容字段，AC 页面及资源导出 | 工程维度转轨交。局点隔离键与工程车站分别处理 |
| AC、Radio、AP 在线状态 | AcManagementView、AcRepository、fit_ap_resource_export | 无线管理负责运行观测。迁移旧页面前保持刷新与查询可达 |
| 双端收光 | optical_current、device_optical_modules | 无线页面分侧查询，展示来源、端口、采集时间及缺失状态 |
| 设计点位关联与历史 | RailApDesignAssociation、rail_ap_design_association_history | 归属轨交，按版本显式同步 |

L4 消费者包括设备维护、无线资源导出、轨旁 AP 聚合、工程组织、设计版本及旧迁移包。当前 Vue 调用点只有设备档案页挂载 DeviceArchiveMaintenanceDialog。组织结构通过 InfrastructureStationWorkbench 的工程编辑入口维护归属。API、导出分页与旧包映射应在后端阶段用同一局点的契约测试覆盖。
