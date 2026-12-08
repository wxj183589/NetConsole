# 三域逻辑模型与实际存储

2026-12-08 使用 SQLite URI mode=ro 和 query_only 检查两个数据根下 sites/*/db/devices.db。开发四库，目标九库。下表是开发 hzdt-09 当前结构与目标服务间的映射。

| 业务实体 | 现有持久化标识 | 关系与约束 |
| --- | --- | --- |
| 设备与接入 | devices.device_uuid、device_lldp_neighbors、device_optical_modules | 局点内设备与接口产生物理证据 |
| AC 与实际 AP | ac_fit_ap_resources.ac_device_uuid / ap_uuid / serial_identity_key | 保留 AC 上下文、Radio 原始状态、实体消歧 |
| 收光观测 | optical_current.side / ap_identity / switch_device_id / switch_interface / rx_dbm / collected_at | 先确定观测侧，再通过设备、端口定位样本。历史在 optical_history |
| 工程归属 | rail_infra_ap_assignment.ap_identity_entity_id / station_uid / section_uid / direction / area_type | 人工确认的工程关系独立于 LLDP |
| 设计版本与点位 | rail_ap_design_version.id / project_id，rail_ap_design_point.version_id / point_id | 点位身份由 rail_ap_design_point_identity 保存，版本快照有独立行 |
| 绑定与审计 | rail_ap_design_association.point_id / version_id / ap_uuid / review_required，rail_ap_design_association_history | 绑定独立于点位和运行实体，历史需保留 |

开发 hzdt-09 有 119 台设备、191 条实际 AP 资源、3 个设计版本、680 条点位身份、870 条版本点位、2 条关联及 2 条关联历史。附件中提到的 490 个设计点位需要按项目和版本核实，不能将跨版本行数与单版本点位数比较。

目标 hzdt-09 有 117 台设备、189 条 AP 资源。目标 hzl10 有 948 条资源，开发同名局点为 939 条。开发独有 demo，目标另有六个开发根缺少的局点。迁移应以目标逐局点保留业务事实，在 staging 按稳定 ID 合并经核验的工程记录。不同来源的数量差不能作为删除依据。

## 轨交工程写入现状（d155f504）

轨交 Schema v7 的 `rail_ap_engineering` 以 `ap_uuid` 唯一约束保存手工工程资料。`rail_ap_engineering_read` 优先选择轨交行，无轨交行时读取旧 AC 元数据。保存前后值与实体写入位于同一 SQLite 事务，审计表为 `rail_infra_relation_audit`。AP 与设计点位通过原设计关联表保持独立。`devices.station`、`devices.project_phase` 仍有历史消费者，设备域完全收口待验收。

## 2026-12-08 九局点 staging 复核

轨交 Schema v8 新增 rail_device_engineering，主键 device_uuid 引用设备身份。工程站点 ID、归档站名和建设阶段由轨交写入。现有 devices 站名、站点 ID 和阶段列作为旧查询的兼容投影。工程写入与 rail_infra_relation_audit 同事务提交。

## 数据生命周期与端点权威

AP 侧和交换机侧各自在 SQLite 中保存最近一次有效端点读数和历史。事务提交后由 Core 共享读缓存反映新版本，采集失败单独记录尝试状态。字段、索引及生命周期详见 [字段审查](DATABASE_FIELD_MINIMIZATION.md)、[运行态生命周期](RUNTIME_DATA_LIFECYCLE.md) 和 [AP 身份索引](AP_IDENTITY_MAP_ARCHITECTURE.md)。

## 无线管理 FIT-AP 资源

AC 工作台按局点和控制器读取已有 FIT-AP 资源。列表与详情通过资源 UUID 关联，名称用于搜索。AC 负责分组、在线状态、Radio 和无线运行观测，设备档案提供设备技术身份和物理发现。轨交服务维护站点、区间、里程、方向、设计关联及双侧光衰业务。无线工作台只读展示可核实的物理接入和光衰结果，更新 FIT-AP 资源沿用既有采集任务。
