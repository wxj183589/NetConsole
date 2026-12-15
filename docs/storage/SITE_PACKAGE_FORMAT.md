# 局点数据包格式

NetConsole 使用 ZIP 容器传递局点数据。`.ncsite`、`.ncresult` 与 `.zip` 均在写入前完成 manifest、SHA-256、路径、符号链接、解压大小和 SQLite 完整性校验；校验或预检阶段不会写业务目录。

## 包类型

| 类型 | 扩展名 | 用途 | 导入语义 |
| --- | --- | --- | --- |
| `full_migration` | `.ncsite` | 用户自己的电脑之间换机、完整备份、灾难恢复 | 无需密码，直接恢复完整局点和包内设备凭据 |
| `lightweight` | `.zip` | 数据量较小的局点交换、基础资料交付 | 与完整迁移包使用同一导入入口和恢复事务；恢复当前基础数据及设备凭据，不恢复历史、原始文件、报告或运行时数据 |
| `sanitized_share` | `.ncsite` | 问题分析、交给其他人或公开交流 | 恢复非秘密数据，相关设备标记为需要重新录入凭据 |
| `field_collection` | `.ncsite` | 主电脑下发现场采集资料 | 建立同一 `site_uuid` 的现场基准 |
| `collection_return` | `.ncresult` | 现场采集后回传增量 | 对同一 `site_uuid` 预检后增量合并 |

### 多局点轻量包汇总（仅导出）

“局点与数据管理”可以勾选 1～100 个局点，合并导出为单个 ZIP（`format=netconsole-lightweight-bundle`、`format_version=1`）。汇总包不是上述单局点 Site Package，不直接接入“导入数据包”：

- `sites/<site_id>.zip`：每个原始 v4 轻量包，仍可拆出并独立导入；
- `wps-connections/<site_id>.json`：WPS 文档链接、Webhook、开关、超时和**明文脚本令牌**；
- `table-column-preferences.json`：发起导出的桌面用户当前保存的表格列设置；
- `manifest.json`、`README.txt`：选中的稳定站点 ID、每个成员的 SHA-256 和敏感信息标记。

这是用户显式选择“包含明文令牌”的可移植备份例外；令牌不进入 manifest、日志、Job 参数或任务结果。汇总包未加密，设备密码和 WPS 令牌均可被 ZIP 持有者读取，必须保存到可信位置。单局点轻量包格式本身不变；WPS 和列设置仅作为独立配置备份，不随原单局点导入动作自动写回本机。失败或取消时不会发布半完成的总包。

当前格式版本为 4。完整迁移包和轻量包均使用 `format=netconsole-site-package`、v4、同一 manifest/checksum 机制；差异由 `package_profile` 和内容清单表达。旧版 `format_version=1/2` 的 `.ncsite` 继续兼容读取，但只按无凭据旧包处理；它们不能因类型名称为 `full_migration` 而恢复已被旧流程清除的凭据。历史上生成的实验性 `format=netconsole-lightweight-package` v1 轻量包只有检查语义，因缺少可恢复核心文件仍不可直接导入。曾短暂生成的实验性 `format_version=3` 加密包不属于当前兼容输入；需要从仍持有原局点数据的来源端重新导出 v4 包。

## 通用 manifest

版本 4 的 `manifest.json` 至少包含：

```text
format / format_version / package_id / package_type
package_profile
site_id / site_uuid / site_name / site_revision / base_revision
created_at / source_platform / contains_credentials / credential_reentry_count
databases / artifacts / checksums
```

新生成的 `full_migration` 与 `sanitized_share` v4 包还携带可选扩展 `site_scope / relation_summary`；`field_collection`、`collection_return` 继续使用各自的同步 manifest 合同。

`full_migration` 还明确记录 `encrypted=false`。包中不包含加密参数、`payload.enc`、迁移密码或凭据冲突策略。当前轻量包额外记录 `required_files`、六个业务 `component_paths`、凭据封装声明和 `checksums.json`，用于确认可恢复核心与业务导出清单没有被删改。

`site_id` 是 Registry 的稳定内部标识；`site_uuid` 是跨电脑判断“是否同一局点”的不可变标识。显示名称可修改，不能参与匹配。新局点会创建 `site_uuid`；Legacy 局点必须先完成只读审计，才允许建立同步标识和导出现场/回传包。

`site_scope.source_directory_name` 记录来源端实际物理局点目录名。`relation_summary.device_groups` 记录关系 schema、来源 scope、分组数、已分组设备数、孤儿引用数以及分组定义/成员关系摘要。真实分组定义和 `device -> group` 关系仍只存于 `devices.db`，manifest 只用于导入前后的无损校验，不建立第二份业务事实。存在扩展字段时会校验 schema、字段类型、来源物理 scope 和摘要；未知 schema 会停止导入。旧 v1/v2/v4 包缺少这些新增字段时继续兼容：导入只在 staging 数据库中可唯一确定一个分组 scope 且没有孤儿引用时重绑定；多 scope 或关系损坏会停止发布。

## 内容与安全边界

完整迁移包是普通 ZIP，直接包含 `manifest.json`、`checksums.json`、`README.txt` 和完整 `site/` 快照。FULL_MIGRATION 必须同时携带 `sync/wps_sync.sqlite`、`sync/baselines/**` 和 `sync/imports/**`，以保留 WPS 当前配置/运行审计、现场回传基准和幂等导入审计；脱敏或 metadata-only 合同可以省略这些 authority。SQLite 通过 Backup API 生成一致副本，每个文件都有 SHA-256；导入先完成路径、符号链接、解压大小、checksum、manifest 和 SQLite 完整性校验，全部成功后才原子发布。任何校验失败都不会发布半个局点。

恢复为不同局点标识或替换 Legacy 中文物理目录时，导入在 staging 中把 `device_groups.site_id` 重绑定为目标物理目录名；分组 ID、名称、排序、空组以及 `devices.group_id` 全部保持不变。重绑定前后会校验分组数量、成员数量、孤儿引用和两类摘要，失败时不发布目标局点。

完整迁移包保留设备用户名、SSH/Telnet 密码、SNMP community 和隧道凭据。WPS Token 只以 `wps_sync.sqlite` 中原有的 Windows DPAPI 密文迁移，导出过程不得解密、重加密为包内明文或复制到 manifest；跨 Windows 用户/电脑后 DPAPI 无法解密时不得把该密文视为有效凭据，必须在目标机重新配置。导入新局点或替换已有局点都直接使用包内设备数据库及其凭据，不提供 `credential_policy`，也不会因来源电脑不同设置 `needs_reentry`。它不要求或接收迁移密码，也不生成加密载荷；导出页和导入预检会明确警告“完整迁移包包含设备用户名和密码”。该包不提供机密性，必须只保存到可信位置。

轻量包保留 `site/site_meta.json` 和通过 SQLite Backup API 生成的 `site/db/devices.db`，因此可沿用完整迁移包的 staging、路径/符号链接、checksum、SQLite 完整性、事务发布和失败回滚流程。其业务清单固定为：设备管理、设备档案、轨道交通基础资料、组织结构、轨旁 AP 业务、地面无人值守配置。设备凭据放在 `security/device-credentials.enc`，使用包密码通过 Scrypt 派生密钥并以 AES-GCM 封装（`password-aesgcm-scrypt-v1`）；投影数据库、manifest、checksums、README 和日志均不写入密码值，导入时需要输入包密码。该传输协议不依赖导出机器的 Windows DPAPI。无人值守只导出配置表，不导出运行历史、MR/Heartbeat/MESH/Syslog/Ping 原始文件。模块没有可用导出数据时，使用受控组件清单标记，不伪造业务内容。

脱敏分享包、现场采集包和采集回传包均不包含秘密。现场采集包仅下发 `site_meta.json`、清洗后的 `db/devices.db`、配置中心资料和车内通信点表，不下发任务历史、大量原始日志或历史报告。导入现场包后，本机在 `sync/baselines/<baseline_id>/` 保存不可变基准。

采集回传包包含：

- 基准 ID 与基准 revision；
- 基准/当前的清洗后 `devices.db` 副本；
- 现场 `tasks.db` 副本（存在时）；
- 基准以后新增或变更的非数据库文件、其 SHA-256、来源电脑和可识别任务 ID；
- 基准中已消失文件的删除请求。

所有包都排除 SSH 主机密钥确认、本机 Agent 地址、窗口布局、运行队列、缓存、锁、`.part`、WAL/SHM 和本机运行日志。除 `full_migration` 和 `lightweight` 外，其他包还必须清空 `devices` 表中的密码、SSH/Telnet 密码、SNMP community 和隧道密码。清洗前确有凭据或旧包可确认已配置认证方式的设备会获得非秘密 `needs_reentry` 标记；manifest 的 `credential_reentry_count` 只记录受影响设备数。

轻量包在包层面不包含历史数据库、原始采集文件、报告/制品、缓存、临时文件、备份或 staging 内容；其 `devices.db` 只作为当前基础业务恢复核心，不等同于把这些大型目录打包进来。

导入 `sanitized_share` 或旧无凭据 `.ncsite` 后，设备列表显示“需重新录入”，API 返回 `credential_status / credential_source / credential_error_code`。连接测试在创建 Job 前返回 `CREDENTIAL_REENTRY_REQUIRED`，不会使用空密码尝试认证。设备编辑时密码留空保留原值，输入新密码会替换并在凭据完整后清除重录标记，只有显式“清除已保存值”才删除秘密；普通 DTO 只返回配置状态，不回传旧明文。Electron 本机编辑页可在用户点击眼睛后，通过 Desktop/`127.0.0.1`/短期会话保护接口按字段读取，关闭编辑器即清理本次显示值。完整迁移包导入后若真实凭据完整则保持 `available / local_database`。

## 回传预检与合并

回传包必须匹配本机一个 `site_uuid`。预检显示新增/重复文件、任务、可自动更新记录、冲突、删除请求、无效数据和预计空间；实际写入前创建 `files/backups/sync-import-<id>/` 恢复快照。相同 `package_id + package SHA-256 + base_revision + raw_only` 重放直接返回原导入审计，不递增局点 revision，也不再创建完整数据库快照；相同 `package_id` 但内容 hash 不同会拒绝。

- 原始文件按 SHA-256 去重；同路径不同内容不覆盖，转存为 `files/sync-imports/<日期>/<来源电脑>/<导入ID>/...`。
- `tasks.db` 按 `task_id`、`event_id` 合并；完整成功优先于部分完成、失败、已取消和运行中，同等级仅在回传结果更完整时更新。
- `task_results`、ref-only snapshot/event 和 `online_mr_task_sessions` 在同一事务中
  合并并校验引用。Online MR mapping 的 `site_id` 可匹配目标 Registry stable
  ID，或目标 `SiteRecord` 明确提供的显示名/物理目录名 alias；任意其他局点值
  继续 fail closed，不能从回传数据自行扩展 alias。
- `devices`、`collect_runs`、`device_facts`、FIT-AP/AP 实体及其带 UUID 的快照/历史记录按稳定 UUID 三方合并。双方修改同一字段且值不同，会要求选择本地值、回传值或手工值。
- 未提供稳定 UUID 的旧基础资料或派生表不会被按本地自增 ID 猜测合并；预检会计入“未支持记录”，导入时保留本机数据，不会静默覆盖。
- 删除请求默认只展示和记录，不自动删除设备、AP、列车、原始文件、报告或历史数据。

回传合并在数据库事务中执行；文件先复制到受控位置。每个待创建文件在复制前写入 durable journal，数据库、`site_meta.json` 和 audit 使用 `PREPARING / PREPARED / APPLYING / APPLIED` 状态协调。普通失败和进程中断都会恢复数据库快照并删除本次精确登记的新增文件；只有 APPLIED journal 与 package hash、audit、applied revision 一致时，启动恢复才保留提交结果。
