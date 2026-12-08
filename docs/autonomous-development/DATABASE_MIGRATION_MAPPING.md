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

## 2026-12-08 九局点 staging 复核

devices.device_uuid 对应 rail_device_engineering.device_uuid。回填保留原 station_id、station、project_phase 和 updated_at。hzl10 两侧各自独有的 42 个设备 UUID 的名称与规范地址成对匹配，保留生产身份。杭州 9 号线的开发测试设备及其两个 AP 排除。开发附件按同局点 UUID 和完整批次路径定位，文件散列记录在 verified-development-attachments.json。

## 2026-12-08 最新候选复核

hzl10 采用内网设备 UUID，在线 MR 使用 AC UUID 核实控制器后重建跨库 snapshot_id。交换机 RX 仅使用明确的交换机来源，缺证 TX 留空。

## 2026-12-08 全新核心 Schema 九局点重建

每个局点先归档旧 devices.operation_status、operation_status_reason、operation_status_updated_at、operation_status_updated_by 和 device_uuid。五个含旧列的局点共归档 414 行。宁波12旧局点键由目录名 SHA-256 派生，按 AP UUID、MAC、侧别和采集时间验证，旧现值 1,894 行留在归档，18,910 行历史保留原始时间并重挂正式局点键。

重建工具从产品空库的 DDL 创建每个候选库。杭州9号线加载正式 AP_DESIGN_SCHEMA 并保留 870 点位记录、680 稳定点位身份、2 活动关联及 2 历史。hzl10 和宁波10号线加载正式 OUTBOX_SCHEMA 并保留 880、907 行 history_state。缺少 neighbor_name 的旧光衰表使用产品字段默认值。旧 Wi-Fi 勘测空表、宁波12一条停用云同步模块配置以及六个局点停用的 SNMPv3 旧配置留在指纹校验后的转换输入中。恢复这些数据依赖保留库及清单，备份须一并保留。

字段类型、源与目标索引、字段差异见 Workspace 下 test-data/NetConsole/v124-legacy-optical-conversion/field-mapping.json。每站原始逐表字段及行指纹见同目录局点 manifest.json；正式模板逐表结果和字段处置记录见 test-data/NetConsole/v124-release-site-assembly/site-schema-reconciliation.json。
