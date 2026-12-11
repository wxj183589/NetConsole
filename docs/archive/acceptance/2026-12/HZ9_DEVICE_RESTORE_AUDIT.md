# HZ9 设备恢复审计

## 权威源对账

使用 Workspace `test-data/NetConsole/production-backup-01a2524b/NetConsoleData/sites/hzdt-09/db/devices.db`，经 SQLite 只读事务按设备 UUID 重新比对。

| 身份字段 | 有值匹配 | 源缺值 |
| --- | ---: | ---: |
| 设备 UUID | 117/117（100%） | 0 |
| 设备 MAC | 10/10（100%） | 107 |
| 设备序列号 | 10/10（100%） | 107 |

MAC 优先取设备档案值并规范化，缺失时取设备采集事实。序列号取采集事实并规范化大小写及空白。源缺值设备不计入 MAC 和序列号的分母。候选与源的设备名称、系统名称、地址和业务范围字段，以及共有的非秘密采集配置字段逐行一致。历史设备名称 `device_facts_history` 在该备份和候选均为 0 行。按任务状态计数均为 339 条。

LLDP 稳定关系键由设备 UUID、本端规范化接口、Chassis 类型和 ID、远端规范化接口构成。源与候选均为 251 行及 251 个唯一键，缺失与新增均为 0。接口 1076 行逐键保留。AC 与 AP 的 UUID 关联由 189 行变为 189 行，源关联缺失为 0。补充证据位于 Workspace `test-data/NetConsole/domain-evidence-01a2524b/v124-device-restore-hzdt-09.json`。

## 候选独立重开

局点 `hzdt-09`。候选为 Workspace `test-data/NetConsole/v124-hangzhou-final`，上游比对为既有 `v124-final-root-candidate` 中同局点的数据库。打开两个库的只读事务，读取并核对每行设备、分组、工程归属及关系键。首次和独立 Python 进程重开均得到 117 台设备，无比对差异、重复 UUID、重复标准化管理地址或外键违规。SQLite `integrity_check` 为 `ok`。

| 凭据检查 | 设备数 |
| --- | ---: |
| 已启用 SSH，应用能解析本地凭据 | 116 |
| 已启用 Telnet，应用能解析本地凭据 | 1 |
| 已启用 SNMP，缺少 community | 116 |

候选数据库有 117 行保存设备登录密码，按含密工作库管理。证据只保留设备标识、关系字段和凭据状态。真实设备登录及 SNMP 连通性为 `NOT VERIFIED`。

逐行读回证据位于候选根下 `hzdt-09-device-audit-initial.json` 和 `hzdt-09-device-audit-reopen.json`。两份 SHA-256 均为 `d11a609c3139df43cfae6911fe7ee7b4a2ee3e6bead19a35a5c7d3d5218b743e`。关系范围和计数见 [两站关系矩阵](../../../autonomous-development/DEVICE_RELATION_RESTORE_MATRIX.md)。

## 光衰恢复

AP 侧恢复 189 个当前端点和 186 个可核实的上一次不同状态。交换机侧恢复 473 个当前端口和 401 个上一次不同状态。当前交换机读数中 0 个核对到原始 CLI，其余由同侧注册采集事实核实。AP 当前值均有注册任务和直接采集行，原始回显缺失。136 条交换机设备事实缺少有效测量或与原始读数不符，保留逐条原因。独立进程逐项比对 previous 清单和 SQLite，所有 previous 均早于 current。候选根的 hzdt-09-optical-reconciled.jsonl 和 hzdt-09-optical-previous.jsonl 保存决策与来源键。
