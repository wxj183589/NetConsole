# 设备资产删除安全契约

## 适用范围

本契约只适用于设备管理的受控物理删除，不授权删除局点、任务、配置备份、采集历史、工程关系历史、原始日志、报告或其他业务资产。当前局点由 `DeviceManagementWebService` 解析，客户端不能指定数据库路径，也不能跨局点使用确认令牌。

设备管理提供以下入口：

- `POST /api/device-management/devices/deletion-preflight`：返回设备身份、工程关系和外部引用诊断。历史引用是保留提示，不再作为禁止删除设备主体的条件；设备缺失、revision 冲突或检查失败仍明确返回失败状态。
- `POST /api/device-management/devices/delete-confirmation`：为当前局点、排序后的精确 UUID 集合和当前 `base_data_revision` 签发短期一次性令牌，同时返回设备名称、管理 IP 和历史数量摘要。
- `POST /api/device-management/devices/batch-delete`：校验令牌后执行单台或批量事务删除。批量请求要么全部提交，要么全部回滚。

以上动作继续受 `module.devices`、`capability.devices.write` 和现有桌面会话/授权边界保护，不新增绕过 Feature Gate 的入口。

## 确认令牌与并发

确认令牌只绑定签发时的：

- 当前局点；
- 去重并排序后的完整设备 UUID 集合；
- `base_data_revision`；
- 到期时间。

UUID 集合、局点或 revision 任一不一致时拒绝执行。令牌过期、伪造或已被其他请求占用时返回结构化冲突；不能使用 preflight 结果、客户端缓存或旧 token 替代确认令牌。

令牌只允许一个执行者进入删除事务。首次执行成功后缓存同一令牌的结果，完全相同的重复提交返回原结果，不再次删除或重复写审计；并发重复提交不能观察到部分删除。删除开始前若设备或 revision 已变化，事务不写入任何数据，调用方必须重新确认。

## 事务删除边界

`DeviceRepository.delete_many_by_uuid` 使用 `BEGIN IMMEDIATE`，先验证所有目标和期望 revision，再在同一事务中完成审计、当前态清理和设备主体删除。任一目标缺失、revision 变化、约束失败或异常都会整体回滚。

随设备主体删除的当前内容包括：

- `devices` 设备主体、当前凭据及凭据状态；
- 当前分组归属和当前设备运行/采集投影；
- 当前接口、光模块、LLDP 和设备事实投影；
- 当前工程设备关系、关系状态和不再有效的 AC/FIT-AP 当前投影；
- 其他设备当前 LLDP 中指向目标的 `neighbor_device_uuid`，该字段清空但观测记录保留。

删除前向 `device_deletion_audit` 追加不可变身份快照，至少记录 UUID、名称、管理 IP、厂商、型号、序列号、完整设备快照、历史数量、删除时间和操作者。工程当前关系在删除前写入关系历史，不能用删除当前关系覆盖或改写既有历史。

必须保留：

- Task Center 的任务快照、事件、结果和日志；
- 配置快照、备份文件及差异；
- 设备事实、接口、光模块、LLDP 的历史和 recent 变化证据；
- 工程关系历史、审计记录和删除审计；
- AC/FIT-AP 历史、历史报告、原始证据及其他设备/局点数据。

删除事务不依赖数据库 `CASCADE` 清理这些历史表，并在提交前复核受保护历史计数没有减少。历史消费者应优先使用删除时保存的身份快照；不能因设备主体已不存在而把历史任务或报告显示成未知来源。

## 绕过保护

- 旧 `DeviceRepository.delete(device_id)` 继续抛出 `ASSET_DELETION_NOT_AUTHORIZED`，阻止 legacy `device_crud(action=delete)` 绕过确认流程。
- 只有带期望 revision 的 `delete_many_by_uuid` 供受控 Service 使用；Router、Renderer 或 Worker 不能直接执行 SQL。
- 删除确认不能被“设置为不参与当前调试”、隐藏按钮或软删除替代。
- 本契约不声称限制用户直接编辑 SQLite 或使用外部维护工具；这些行为不属于受支持产品入口。

## Schema 迁移与回滚

数据库升级为新的 rail infrastructure schema 时，受控迁移执行以下操作：

1. 使用现有单数据库迁移备份机制创建并校验备份；
2. 创建 `device_deletion_audit` 及不可变保护；
3. 移除旧的 `trg_rail_history_protect_devices` 无条件删除阻断；
4. 增加当前事实所有者保护，阻止采集迟到响应为已删除设备重新创建 current 投影；
5. 更新 schema version 并完成完整性检查。

回滚不是反向删除审计或手工重建设备。需要回退迁移时，停止相关写入，恢复迁移前受控备份，并恢复该版本对应的旧触发器和应用代码；这会同时放弃备份之后的全部数据库写入，因此必须作为显式维护操作评估。未执行真实局点迁移前，不得把临时数据库测试报告为生产迁移完成。

## 验证要求

删除功能只使用 `tmp_path` 和合成设备验证，禁止对 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev` 执行破坏性测试。至少覆盖：单台/批量删除、目标缺失整体回滚、revision 冲突、令牌过期/错配/重复/并发、故障注入回滚、跨局点隔离、当前态清理、历史计数不变、删除审计身份快照，以及删除后迟到 current 事实写入被拒绝。
