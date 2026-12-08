# 杭州 4 号线信号 B 网恢复报告

原注册 ID 为 `legacy-59b885329893`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/杭州地铁4号线-信号-B网`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/杭州地铁4号线-信号-B网`。正式注册和回滚已验证。

| 业务计数 | 原备份 | 候选 | 本轮隔离落盘后 |
| --- | ---: | ---: | ---: |
| 设备 | 1 | 1 | 未落盘（首次审计） |
| FIT-AP | 0 | 0 | 未落盘（首次审计） |
| LLDP Current | 0 | 0 | 未落盘（首次审计） |
| 双侧光衰 Current | 0 | 0 | 未落盘（首次审计） |
| 光衰异常事件 | 表缺失 | 0 | 未落盘（首次审计） |
| 轨交组织节点 | 表缺失 | 0 | 未落盘（首次审计） |
| AP 设计点位 | 表缺失 | 表缺失 | 未落盘（首次审计） |

## 侧库和附件

候选清单 69 个文件，合计 387,423,871 逻辑字节。含 9 个其它 SQLite 文件、2 个 ZIP 和 57 个其它文件。按长度及 SHA-256 对账，68 个清单文件与原备份相同，主库有预期的 Schema 迁移差异。文件一致性覆盖清单内附件，业务引用完整性仍须回放。

独立信号网络，设备关系和跨站隔离待安装态核验。
本轮无单独登记的缺件数量。

## 安装态与回滚

主库源码内存升级通过，迁移保全设备 UUID，integrity_check 为 ok，外键违规为 0。磁盘落盘、安装版操作、实际注册及撤回待验。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 安装版主库隔离验收

安装版 1.5.24.0 使用复用的隔离验收根，从控制局点 hzdt-09 经数据管理页确认切换至 legacy-59b885329893，API 返回目标局点和隔离根。独立重启读回同一目标局点。两次进程退出码均为 0。独立 SQLite 只读检查读回 1 台设备，quick_check 为 ok，外键违规为 0。

验收范围为单站主库、注册元数据、切换和重启，附件、侧库及现场采集另待验收。本站主库切片已逐站释放。Workspace 收据位于 test-data/NetConsole/_runs/domain-recovery-1524/legacy-59b885329893-installed-ui-receipt.json，SHA-256 为 e7aa81965db1f280f889e3d6c61c6edf6e08e2af46079ada09c05b487caa7b68。

## 正式根事务与独立进程复核

在正式根 `D:\NetConsoleData-124` 依次完成注册、撤回和再次注册，三次注册表站数为 4 → 3 → 4。撤回后注册表逐字节恢复，SHA-256 为 `C267C27F6E49F2785039CAD8B1CCD1E583209CE5D8A2F9C50D343053C1981211`。正式应用配置、存储身份和原注册表均留存了切换前的校验副本。

重新注册后，以独立只读进程核验 69 项文件的 SHA-256 和长度、10 个数据库的完整性与外键、2 个 ZIP 的 CRC。来源和正式设备数均为 1，FIT-AP 数均为 0，设备 UUID、MAC、类型和厂商的逐项差异为零。原有业务表计数见本机 `test-data/NetConsole/_runs/domain-recovery-1524/hz4b-final/formal-readback.json`，注册往返摘要见同目录 `formal-transitions.json`。

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-five-sites.json`，SHA-256 为 `c4f4cda0fcb969b5f8fbaa85f5e9504802a51e04ef42e219cdf080cad0a935bc`。
