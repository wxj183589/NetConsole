# 最终数据迁移状态

**生产切换 BLOCKED，2026-12-08。** 生产九局点仍为运行基线。备份位于 Workspace 下 `test-data/NetConsole/production-backup-01a2524b/NetConsoleData`。相邻 sha256-manifest.jsonl 包含每个文件的路径、长度及源和备份的 SHA-256。45,174 个文件，44.75 GiB，16,294 个子目录，双向清单及文件散列差异均为零。源权限记录在 permissions.acl。完整应用及权限还原尚待演练。

附件按 sites/<局点>/files 下的完整相对路径区分文件和会话目录。hzdt-09、hzl10、宁波地铁12号线分别有 103、174、70 条引用在生产和开发对应位置未解析。另有仅在开发存在的路径，未将同名跨批次日志认定为原件。证据见 attachment-classification.json 和 attachment-archive-search.json。此处为首次盘点，最终 staging 核验见下文。

`PRODUCTION_DATA_MODIFIED=0`
`DATABASES_REMOVED=0`

## 2026-12-08 九局点 staging 复核

生产切换 BLOCKED。已按用户决定保留 347 条缺件引用，开发根中 428 个文件引用和 1,067 个目录引用补入 5,323 个去重文件。现有生产安装后端在隔离的 staging 数据库内存副本上重放真实 AcRepository.upsert_fit_ap_metadata 保存后，旧 AC 表出现新里程，轨交视图仍显示原里程。继续使用该安装态会导致程序间工程数据分歧。证据为 installed-writer-compatibility.json。staging 与生产备份分别保存在 test-data/NetConsole/domain-staging-01a2524b 和 production-backup-01a2524b。生产目录切换以及目标根真实 Electron 验收均未执行。

最终 staging 清点 50,006 个文件，其中 44,674 个来自生产原件、5,323 个来自已核验开发附件、9 个为重建设备库。与逐文件清单双向比对，额外、缺失和 SHA-256 差异均为 0。证据见 final-staging-files.jsonl 及 final-staging-verification.json。

隔离演练完成实际目录切换及回滚。切换后的 50,006 个文件和回滚后的 45,174 个文件逐一校验通过，原 16,294 个子目录恢复。证据为 rollback-drill-switched-verify.json 和 rollback-drill-restored-verify.json。

## 2026-12-08 内网 hzl10 候选复核

用户确认以开发根 sites/hzl10/db/devices.db 的内网 UUID 为权威。该候选保留 76 个设备 UUID。生产独有的 9 个 AP 分别由序列号、MAC、同一 AC 和 10 个成功的资源批次支持。单事务加入 9 个实体、9 个资源、90 条近期资源记录、18 条 Radio 身份证据及 18 个所需采集批次。SQLite integrity_check 通过，foreign_key_check 返回零行。

光衰历史按业务键比较。生产独有 12,031 个键，候选加入 4,715 条，其余 6,797 条端点读数证据不足，519 条身份未通过。新增端点当前值 7 条，另 11 条暂存备份。已合入记录和未合入记录的源行、指纹和原因见 Workspace 下 test-data/NetConsole/domain-evidence-01a2524b/intranet-production-delta-843f0c417d51.json。此轮采用整条记录校验，缺乏独立交换机 TX 来源会连同同条 RX 暂缓，尚需对可独立验证的 RX 做字段级对账。

同一证据目录中的 intranet-evidence-file-import.json 记录了 5,252 个原有匹配文件及 4,386 个新增内网文件。intranet-sqlite-attachments.json 记录 72 个新增 SQLite 证据库，每个均通过逐表内容哈希、完整性及外键核验。此数据选择已使此前 50,006 文件的候选清单失效。最终九局点目录、无人值守侧库和目标根验收仍待复核，生产切换未执行。
