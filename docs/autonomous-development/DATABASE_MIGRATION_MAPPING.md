# 历史数据迁移映射

| 来源 | 目标归属 | 对账键与规则 |
| --- | --- | --- |
| devices | 设备档案 | 局点 UUID、device_uuid，保留连接及身份 |
| devices.station、project_phase | 轨交 | 保存原值及来源，映射到核验过的工程 UID 和阶段 |
| ac_fit_ap_resources | 无线 | 保留 AC 上下文、稳定 AP 身份、序列号和冲突审计 |
| ac_fit_ap_metadata | 轨交 | 保留人工站点覆盖、方向、里程、备注和更新时间 |
| device_lldp_neighbors、device_optical_modules | 网络设备 | 物理设备、端口、采集来源与时间 |
| optical_current、optical_history | 无线分侧观测 | 按观测侧及原始事件键对齐，保留失败与缺测 |
| rail_infra_ap_assignment | 轨交实际归属 | 实体、区域、车站、方向、区间 UID |
| rail_ap_design_project、rail_ap_design_version、rail_ap_design_point_identity、rail_ap_design_point | 轨交设计 | 按稳定点位和版本恢复项目、身份、版本快照 |
| rail_ap_design_association、rail_ap_design_association_history | 轨交绑定与历史 | 按点位、版本、实际 AP 核验绑定、解除、更换和历史操作 |

生产 hzdt-09 缺少开发库已有的设计表。缺表、空表及存有业务事实的表分别记录；其他历史数据库及附件仍需按物理清单核对。

## 已实施的映射

`ac_fit_ap_metadata` 的 17 个业务及时间字段进入 `rail_ap_engineering`，键为实际 AP 的 `ap_uuid`。九库源字段集合对目标执行 EXCEPT，缺行均为零。设计增量先核验局点 UUID、设计 Schema、列、活动 AP 及外键，再按事务导入。杭州 9 号线两条活动绑定与两条历史记录保留。设备一期/二期冲突按生产原值保留。
