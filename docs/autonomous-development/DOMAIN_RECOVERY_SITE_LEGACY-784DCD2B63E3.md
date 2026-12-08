# 宁波 10 号线恢复报告

原注册 ID 为 `legacy-784dcd2b63e3`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/宁波地铁10号线`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/宁波地铁10号线`。正式注册和回滚已验证。

| 业务计数 | 原备份 | 候选 | 本轮隔离落盘后 |
| --- | ---: | ---: | ---: |
| 设备 | 116 | 116 | 未落盘（首次审计） |
| FIT-AP | 914 | 914 | 未落盘（首次审计） |
| LLDP Current | 1064 | 1064 | 未落盘（首次审计） |
| 双侧光衰 Current | 1826 | 1826 | 未落盘（首次审计） |
| 光衰异常事件 | 101 | 101 | 未落盘（首次审计） |
| 轨交组织节点 | 15 | 15 | 未落盘（首次审计） |
| AP 设计点位 | 表缺失 | 表缺失 | 未落盘（首次审计） |

## 侧库和附件

候选清单 3,970 个文件，合计 844,275,540 逻辑字节。含 137 个其它 SQLite 文件、1 个 ZIP 和 3831 个其它文件。按长度及 SHA-256 对账，3,969 个清单文件与原备份相同，主库有预期的 Schema 迁移差异。文件一致性覆盖清单内附件，业务引用完整性仍须回放。

22 列车记录待安装态核验。
本轮无单独登记的缺件数量。

## 安装态与回滚

主库源码内存升级通过，迁移保全设备 UUID，integrity_check 为 ok，外键违规为 0。磁盘落盘、安装版操作、实际注册及撤回待验。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 安装版主库隔离验收

安装版 1.5.24.0 使用复用的隔离验收根，从控制局点 hzdt-09 经数据管理页确认切换至 legacy-784dcd2b63e3，API 返回目标局点和隔离根。独立重启读回同一目标局点。两次进程退出码均为 0。独立 SQLite 只读检查读回 116 台设备，quick_check 为 ok，外键违规为 0。

验收范围为单站主库、注册元数据、切换和重启，附件、侧库及现场采集另待验收。本站主库切片已逐站释放。Workspace 收据位于 test-data/NetConsole/_runs/domain-recovery-1524/legacy-784dcd2b63e3-installed-ui-receipt.json，SHA-256 为 019f9c52f05bc4ed4b52fb71059d86a66cccdaf193120e516bac5e9c84da1f40。

## 正式根事务与独立进程复核

在正式根 `D:\NetConsoleData-124` 依次完成注册、撤回和再次注册，三次注册表站数为 8 → 7 → 8。撤回后注册表逐字节恢复，SHA-256 为 `2492AE601D066F956A25217934939EA721837E64C73845E3922CB1E89C3E13D8`。正式应用配置、存储身份和原注册表均留存了切换前的校验副本。

重新注册后，以独立只读进程核验 3970 项文件的 SHA-256 和长度、138 个数据库的完整性与外键、1 个 ZIP 的 CRC。来源和正式设备数均为 116，FIT-AP 数均为 914，设备 UUID、MAC、类型和厂商的逐项差异为零。原有业务表计数见本机 `test-data/NetConsole/_runs/domain-recovery-1524/nb10-final/formal-readback.json`，注册往返摘要见同目录 `formal-transitions.json`。

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-three-ningbo-sites.json`，SHA-256 为 `da97e3be5ef5a32f8f4a2c01ebc48cb64705cf4dbe03d833536b5beba05317e6`。
