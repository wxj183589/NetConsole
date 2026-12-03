# 设备删除外部引用与保留矩阵

本矩阵依据源码、Schema、Repository/Query 和隔离夹具，不扫描真实业务数据。`VERIFIED` 只表示指定查询或事务边界已有可执行验证，不能把未命中解释为历史不存在。

设备主体允许通过受控确认流程物理删除，但外部引用默认作为需要保留和继续可识别的历史证据，而不是删除设备主体的阻断条件。设备缺失、局点/UUID 集合不匹配、revision 冲突、令牌无效或事务校验失败仍必须阻断。

| 领域 | 身份/结构 | 删除时处理 | 保留与验证状态 |
| --- | --- | --- | --- |
| 设备身份/凭据 | `devices`、`device_credential_states`，UUID/numeric id | 删除主体、当前凭据和凭据状态；先写 `device_deletion_audit` 身份快照 | 精确 UUID VERIFIED；删除审计保留名称、IP、厂商、型号、序列号和原始快照 |
| 设备当前采集投影 | `device_facts`、interfaces/optical/LLDP current | 删除目标拥有的 current；其他设备 LLDP 只清空 `neighbor_device_uuid` | 所有者触发器阻止已删除设备被迟到写入重新创建 current |
| 设备采集历史 | fact/interface/optical/LLDP history、`device_fact_recent` | 不删除、不改写 | 事务前后计数复核 VERIFIED；旧名称/JSON 间接引用仍作为历史保留 |
| 配置快照/备份 | `config_snapshots`、备份和差异文件 | 不删除文件或数据库记录 | 精确 `device_uuid` 计数 VERIFIED；文件生命周期仍由配置域管理 |
| 任务/队列/导出 | tasks DB 的 snapshots/events/results、Artifact | 不删除、不级联；确认页面只显示关联数量 | 精确 task device 字段计数可验证；JSON 参数和旧 Artifact 完整索引 NOT_VERIFIED，因此全部保留 |
| AC/FIT-AP 当前 | AC summary、FIT-AP resource/detail/radio/unauthenticated current | 删除以目标为 owner 的 current 投影 | 不能删除其他 AC 或 AP；当前表清理需精确 `ac_device_uuid` |
| AC/FIT-AP 历史 | resource/unauthenticated/LLDP/optical history、recent | 不删除、不改写 | 精确 AC UUID 计数 VERIFIED；AP UUID、MAC 和别名链继续保留 |
| AP Identity | entities/mac aliases/conflicts/radio evidence | 不做全域级联；仅清理明确属于 current ownership 的投影 | 历史身份和冲突证据保留；MAC 归并链完整性 NOT_VERIFIED |
| 工程当前关系 | device project/link/section、AC service、train MR、relation state | 删除前追加关系历史，再删除当前关系/状态 | 精确 device UUID VERIFIED；删除会推进 `base_data_revision` |
| 工程关系历史/审计 | relation history、audit、ended MR rows | 不删除、不改写 | 旧 `trg_rail_history_protect_devices` 迁移移除，但历史表仍受独立不可变约束保护 |
| Ground/PositionEngine | inventory/endpoints、heartbeat/syslog/position/ping、active/archive | 不在设备删除事务中清理历史或原始数据 | UUID/id 精确引用可诊断；压缩归档、轮转段和 MAC 映射 NOT_VERIFIED，全部保留 |
| MESH | catalog、profiles/sessions、parsed/raw/exports | 不删除 | catalog 精确列可诊断；per-MR 解析库/raw/link/report 完整性 NOT_VERIFIED，全部保留 |
| Online MR | session metadata、parsed/raw/outputs | 不删除 | 有界元数据命中可展示；归档包/旧目录/重复命名 NOT_VERIFIED，全部保留 |
| 历史报告/Excel/文件索引 | exports、下载、backups、ZIP/JSON/CSV/XLSX | 不读取内容、不清理 | NOT_VERIFIED；删除审计提供后续显示所需身份快照 |
| Host Key/终端/SFTP/Traffic | host/IP/id、路径、JSON | 不由设备删除事务级联 | 非 UUID identity 链 NOT_VERIFIED；IP 不等同 UUID，历史继续保留 |
| 未登记或未来来源 | 非标准旧表、离线制品、缓存 | 不清理 | NOT_VERIFIED，保留并通过删除审计维持身份追溯 |

## 正式调用链

`DeviceManagementView` 单台/批量删除 → Renderer API `delete-confirmation` → `DeviceManagementWebService.issue_delete_token` → `DeviceRepository.deletion_preview` → 用户确认 → `batch-delete` → `DeviceManagementWebService.delete_devices` → `DeviceRepository.delete_many_by_uuid`。

确认令牌绑定当前局点、精确 UUID 集合和 `base_data_revision`。Repository 在 `BEGIN IMMEDIATE` 中再次验证 revision 和全部目标，追加删除审计/关系历史，清理 current，复核历史计数，再删除主体并原子提交。删除后 Renderer 通过设备库存事件刷新设备管理、档案和分组计数；迟到列表响应不能重新显示已删除设备。

`legacy_tasks` 的 `device_crud(action=delete)` 仍调用单设备 `DeviceRepository.delete`，该入口固定拒绝，不能绕过确认令牌。AC 的 `/fit-aps/delete` 是独立的受控设备配置/运行资源能力，不是 `devices` 资产删除，其授权不能继承。

## 级联与历史身份

Schema 并不存在从 `devices` 覆盖所有历史域的完整 FK 图，因此禁止依赖 `ON DELETE CASCADE` 推断安全性。设备删除事务使用显式表清单清理 current，并使用显式保留清单复核 history。其他设备、局点、任务、原始文件和报告不属于本事务所有权。

历史任务、配置和报告可能仍以 UUID、numeric id、旧名称、IP、MAC、序列号或 JSON 关联。完整跨域索引仍是 `NOT_VERIFIED`，所以这些资料全部保留；`device_deletion_audit` 的不可变身份快照是设备主体删除后继续解释历史的正式回退事实源，而不是删除历史的许可。

## 迁移与回滚影响

迁移只移除阻止 `devices` 删除的旧 rail history trigger，并增加删除审计及 current 所有者保护，不降低历史表自身的不变性。迁移前由现有数据库升级机制创建受控单库备份。需要回滚时恢复迁移前备份和旧版本代码/触发器；禁止用反向 SQL 猜测性重建设备或删除审计记录。

历史 Phase 3/4/5 文档记录的是当时 `can_delete=false` 的验收结论，保留作追溯，不代表当前受控删除契约。当前事实以本矩阵、`ASSET_DELETION_SAFETY.md`、生产代码和定向测试为准。
