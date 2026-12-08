# 宁波 12 号线恢复报告

原注册 ID 为 `legacy-dfd356e96ea0`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/宁波地铁12号线`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/宁波地铁12号线`。正式注册和回滚已验证。

| 业务计数 | 原备份 | 候选 | 本轮隔离落盘后 |
| --- | ---: | ---: | ---: |
| 设备 | 100 | 100 | 未落盘（首次审计） |
| FIT-AP | 994 | 994 | 未落盘（首次审计） |
| LLDP Current | 1173 | 1173 | 未落盘（首次审计） |
| 双侧光衰 Current | 3788 | 1894 | 未落盘（首次审计） |
| 光衰异常事件 | 30 | 30 | 未落盘（首次审计） |
| 轨交组织节点 | 12 | 12 | 未落盘（首次审计） |
| AP 设计点位 | 表缺失 | 表缺失 | 未落盘（首次审计） |

## 侧库和附件

候选清单 13,308 个文件，合计 14,523,623,926 逻辑字节。含 136 个其它 SQLite 文件、12 个 ZIP 和 13159 个其它文件。按长度及 SHA-256 对账，13,307 个清单文件与原备份相同，主库有预期的 Schema 迁移差异。文件一致性覆盖清单内附件，业务引用完整性仍须回放。

历史记录的 70 条附件引用在现有来源中未解析。36 列车、1 次地面运行及 1,620 项原始文件登记待安装态核验。


## 安装态与回滚

主库源码内存升级通过，迁移保全设备 UUID，integrity_check 为 ok，外键违规为 0。磁盘落盘、安装版操作、实际注册及撤回待验。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 70 条历史附件引用复核

原备份、历史生产备份、迁移候选的三个宁波 12 站级 `devices.db` 均以 SQLite 不可变只读模式检查。每库有 77 条配置快照目录记录，70 条目标路径均可关联目录记录。三处精确目标路径命中为 0。53 条快照文件有目录摘要，17 条原始日志引用与快照关联，缺少日志自身摘要。按目录类型分为 18 条 diff、18 条 saved、17 条 running、17 条原始日志。

同站、同设备 UID、同快照类型、同目录摘要且复算文件 SHA-256 一致的命中有两条，均属于列车 06 的 CT/CW 交换机。目标为 `20260702_200346.diff`，候选为同设备稍后的 `20260702_200829.diff`。两条历史目标摘要与候选文件均为零字节内容的 SHA-256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。这两条具备在隔离目录重建空 diff 并逐项复核的依据。原始事件文件来源尚待核实，其余 68 条保持 `NOT VERIFIED`。

逐条清单保存于 Workspace `test-data/NetConsole/_evidence/domain-recovery-1524/nb12-missing-attachment-verification/references.json`。本轮只读取站级历史来源，未写入归档、候选或正式局点。

## 隔离重建与剩余分类

已在 Workspace 的 `test-data/NetConsole/_evidence/domain-recovery-1524/nb12-empty-diff-reconstruction/payload` 按原站内相对路径重建两条空 diff。每条均复读确认长度为 0，SHA-256 与对应历史摘要一致。同级 `receipt.json` 提供目标站点 ID、两条相对路径、设备 UID、预期摘要和逐条状态。单站落盘可据此逐件校验，并在目标路径缺失时导入。

其余 68 条均为 `NOT VERIFIED`。16 条 diff、17 条 running 和 18 条 saved 有历史摘要，尚缺同设备同内容的可验证文件。17 条原始日志缺少日志自身摘要，需要原始导出或含日志目录和独立摘要的归档。正式根未写入。

## 安装版主库隔离验收

安装版 1.5.24.0 使用复用的隔离验收根，从控制局点 hzdt-09 经数据管理页确认切换至 legacy-dfd356e96ea0，API 返回目标局点和隔离根。独立重启读回同一目标局点。两次进程退出码均为 0。独立 SQLite 只读检查读回 100 台设备，quick_check 为 ok，外键违规为 0。

验收范围为单站主库、注册元数据、切换和重启，附件、侧库及现场采集另待验收。本站主库切片已逐站释放。Workspace 收据位于 test-data/NetConsole/_runs/domain-recovery-1524/legacy-dfd356e96ea0-installed-ui-receipt.json，SHA-256 为 5f0432ff8cca51859d5e5d9e444f3a366fd58d11136ac314a675c1da1af5ab9c。

## 正式根事务与独立进程复核

在正式根 `D:\NetConsoleData-124` 依次完成注册、撤回和再次注册，三次注册表站数为 9 → 8 → 9。撤回后注册表逐字节恢复，SHA-256 为 `8BA24DAB59A3047D8397A8FD1EDB1B28B5F72AA7AB4D0A20E9E585CD72F3543D`。正式应用配置、存储身份和原注册表均留存了切换前的校验副本。

重新注册后，以独立只读进程核验 13310 项文件的 SHA-256 和长度、137 个数据库的完整性与外键、12 个 ZIP 的 CRC。来源和正式设备数均为 100，FIT-AP 数均为 994，设备 UUID、MAC、类型和厂商的逐项差异为零。原有业务表计数见本机 `D:/NetConsoleData-124/staging/task01-nb12-final/formal-readback.json`，注册往返摘要见同目录 `formal-transitions.json`。

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-ningbo12.json`，SHA-256 为 `a9d45bddb256ed2c1c5c522066191afae337d14852773be1d640543b23a937b5`。
