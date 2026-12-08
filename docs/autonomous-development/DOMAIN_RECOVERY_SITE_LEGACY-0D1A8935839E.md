# 宁波 6 号线恢复报告

原注册 ID 为 `legacy-0d1a8935839e`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/宁波地铁6号线`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/宁波地铁6号线`。正式注册和回滚已验证。

| 业务计数 | 原备份 | 候选 | 本轮隔离落盘后 |
| --- | ---: | ---: | ---: |
| 设备 | 164 | 164 | 未落盘（首次审计） |
| FIT-AP | 602 | 602 | 未落盘（首次审计） |
| LLDP Current | 918 | 918 | 未落盘（首次审计） |
| 双侧光衰 Current | 0 | 1204 | 未落盘（首次审计） |
| 光衰异常事件 | 0 | 0 | 未落盘（首次审计） |
| 轨交组织节点 | 表缺失 | 0 | 未落盘（首次审计） |
| AP 设计点位 | 表缺失 | 表缺失 | 未落盘（首次审计） |

## 侧库和附件

候选清单 505 个文件，合计 1,497,057,833 逻辑字节。含 160 个其它 SQLite 文件、13 个 ZIP 和 331 个其它文件。按长度及 SHA-256 对账，504 个清单文件与原备份相同，主库有预期的 Schema 迁移差异。文件一致性覆盖清单内附件，业务引用完整性仍须回放。

34 列车记录、附件及导入关系待安装态核验。
本轮无单独登记的缺件数量。

## 安装态与回滚

主库源码内存升级通过，迁移保全设备 UUID，integrity_check 为 ok，外键违规为 0。磁盘落盘、安装版操作、实际注册及撤回待验。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 安装版主库隔离验收

安装版 1.5.24.0 使用复用的隔离验收根，从控制局点 hzdt-09 经数据管理页确认切换至 legacy-0d1a8935839e，API 返回目标局点和隔离根。独立重启读回同一目标局点。两次进程退出码均为 0。独立 SQLite 只读检查读回 164 台设备，quick_check 为 ok，外键违规为 0。

验收范围为单站主库、注册元数据、切换和重启，附件、侧库及现场采集另待验收。本站主库切片已逐站释放。Workspace 收据位于 test-data/NetConsole/_runs/domain-recovery-1524/legacy-0d1a8935839e-installed-ui-receipt.json，SHA-256 为 16a321a5908ff1ed14637aba27b67dacc6229fe5d89772868d0f393289802106。

## 历史 MESH 原文逐件核对

六条旧归档路径有两条通过同站原文 SHA-256 核验。两条均指向列车 07 MR-CW 的 2026-06-28 原文，在 `nb6-final` 隔离交付负载的两份侧库中更新了 `archived_path`，保留 `original_path` 和同一份规范位置原文。侧库完整性、外键及更新后的文件清单均通过。

四条列车 07 MR-CT 原文在四处站级来源的文件、gzip 解压内容和 ZIP 成员中均无摘要命中，保持待核验。逐条旧路径、SHA-256、两份侧库前镜像及旧清单保存于 Workspace 的 `test-data/NetConsole/_evidence/domain-recovery-1524/nb6-mesh-relocation/`。运行态 MESH 定位只接受所属 MR 的归档目录内路径，删除入口会重新校验路径归属。宁波 1 候选的 5 条 MESH 记录无同站精确路径缺件。正式根未写入。

## 正式根事务与独立进程复核

在正式根 `D:\NetConsoleData-124` 依次完成注册、撤回和再次注册，三次注册表站数为 6 → 5 → 6。撤回后注册表逐字节恢复，SHA-256 为 `061A07CE800DCDC0DF4384C63460894968D23550A9BA95A3935FB53366BFB926`。正式应用配置、存储身份和原注册表均留存了切换前的校验副本。

重新注册后，以独立只读进程核验 505 项文件的 SHA-256 和长度、161 个数据库的完整性与外键、13 个 ZIP 的 CRC。来源和正式设备数均为 164，FIT-AP 数均为 602，设备 UUID、MAC、类型和厂商的逐项差异为零。原有业务表计数见本机 `test-data/NetConsole/_runs/domain-recovery-1524/nb6-final/formal-readback.json`，注册往返摘要见同目录 `formal-transitions.json`。

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-three-ningbo-sites.json`，SHA-256 为 `da97e3be5ef5a32f8f4a2c01ebc48cb64705cf4dbe03d833536b5beba05317e6`。

## 宁波 6 号线 7cw 正式索引与回放

旧 7cw 与旧列车 07 CW 侧库保有同一批 6 月 28 日原文和 117 个会话。正式档案实际使用 files/rail_transit/mr_raw_mesh 下的独立索引，修复前登记来源为 0。按同站原文摘要及档案身份定向重建，正式索引登记 2 份来源。6 月 27 日和 28 日分库分别包含 301 和 116 个解析会话。两个分库和索引的 integrity_check 均为 ok，外键违规 0。目录和索引的 SQLite Backup API 前镜像共 352,256 字节，分别通过内存回灌和完整性检查。原文沿用既有文件。

6 月 28 日逐行对账得到 2,121 个样本和 4,340 条链路。当前解析规则排除 31 条零值占位行及无效主链快照的 11 条链路，并识别旧版遗漏的 6 条链路。旧库独有会话起于 01:51:52，其主链 LinkCnt 为零。旧库保留供复查。四条缺件均属 CT。

正式安装版 1.5.24.0 在 1920×1080 与 2560×1440 两种窗口中，从规范 CW 档案打开原文尾部，并核对 2026-06-28 01:32:47.495 的 Radio 1、ACTIVE、Peer 和原文 SHA-256。包含独立重启。同窗口调整大小后第二次定位曾超时，2560×1440 使用新进程复测通过。结束时恢复活动站 hzdt-09。按旧别名字面搜索没有单独建立第二份档案。

Workspace 收据位于 `test-data/NetConsole/_runs/domain-recovery-1524/nb6-final/` 的 `formal-7cw-rebuild.json` 与 `installed-7cw-replay-after-rebuild.json`。逐行对账为 `test-data/NetConsole/_evidence/domain-recovery-1524/nb6-07cw-20260628-reconciliation.json`。
