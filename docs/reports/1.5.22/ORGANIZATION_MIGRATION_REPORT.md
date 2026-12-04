# 组织结构迁移与兼容报告

## 迁移决策

本轮未新增数据库表；rail infrastructure schema 从版本 4 提升到版本 5。节点扩展属性和生命周期继续复用既有关系状态、历史和审计表，版本 5 只重建组织节点删除保护触发器，使“已写入删除墓碑的同一受控事务”可以物理删除当前节点行。

设备工程属性继续使用既有 `rail_infra_device_project`：

- `commissioning_stage`：建设阶段；
- `engineering_status`：是否参与调试；
- 主键 `(device_uuid, project_id)` 支持同一设备多个合法建设阶段。

是否参与收集继续使用 `devices.work_scope_status` 既有设备采集契约。组织结构不写入 `collect_enabled`，不把参与调试映射或复制为参与收集。

## 兼容性

- 原 `devices` 行、UUID、列车/MR、AC 多站点服务和历史名称不变。
- 旧数据库没有节点状态时按“未指定、active”读取。
- 旧 API 保留；新增 API 是加法变更。
- 基础资料导入预览、审计和质量检查继续使用原数据源。

## 幂等与回滚

- 保存节点使用关系状态 UPSERT，可重复执行。
- 写入前校验 `base_data_revision`；并发变化返回 HTTP 409。
- 删除在同一事务中先写入稳定 UUID 墓碑、历史和审计，再物理删除当前节点及对应基础资料行；失败时整个事务回滚。
- 合并先迁移当前关系，再写入源节点墓碑并物理删除源节点；整个过程在单一 SQLite `BEGIN IMMEDIATE` 事务内完成。
- 历史恢复可使用墓碑中的稳定身份快照和审计 before 状态重建当前投影；本任务不自动执行恢复写入。

## 数据影响

`PRODUCTION_DATA_MODIFIED=0`
`DATABASES_REMOVED=0`
