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

## 2026-12-08 内网基线最终候选

九个局点主库完整性通过，外键违规 0。hzl10 保留内网 76 个设备 UUID，阶段争议设备经轨交事务保留生产二期。候选共 950 个 AP 实体、948 个 FIT-AP 资源、1,894 个光衰当前值及 25,461 条变化历史。两轮合计加入 9,608 条生产独有光衰历史及 16 个端点当前值。另有 1 条时刻与 RX 相同，519 条身份存疑，1,903 条缺少可核实的侧别读数。原库和原备份保留全部源行。共有的 5,837 个历史键中，22 个仅写入时间不同。补入 Radio 当前 18 条、历史 106 条、LLDP 当前 9 条。域模型退役和读写适配见 37eaee72、2a48cc0c、20a44be9。

无人值守使用内网 42 个端点。4,393 个 AC MESH 批次的 13,179 个文件通过核验，11,158 个不满足归属或文件校验条件的文件转入隔离区。在线 MR 保留内网两个历史会话及对应 78 条链路，任务库合入 6 个历史终态任务。候选文件清单 intranet-final-files.jsonl 共 43,323 条，25,181,999,734 字节。45,174 个生产备份文件再次比对只有 runtime/logs/app.log 发生变化，该日志已有独立 SHA-256 校验副本。

真实源码 Electron 在 hzl10 单库副本以两个尺寸加载详情，重启后列表 948 条，13.YSL 筛选 9 条，AP 和交换机各自显示 −9.86 和 −7.30 dBm，状态过期。应用重启修复见 3ae4bc9d。生产切换为 BLOCKED。旧安装程序的 HKLM DataRoot 仍指向目标，安装目录归管理员所有，当前进程无提升权限。旧写入已在内存副本证实。受控切换需先落实旧入口隔离。全目录新候选的切换恢复、目标根 Electron 和现场连续采集性能尚待验证。

## 2026-12-08 九局点完整隔离候选

候选位于 Workspace 的 `test-data/NetConsole/v124-final-root-candidate`。九个主库取自产品新 Schema 逐表重建结果。实体复制 41,893 个经审核的局点文件，从生产备份恢复九局点注册表及两项 FIT-AP 远程终端参考配置。两项配置的局点均存在，AC 级配置的设备 UUID 在重建库可解析。机器全局配置由安装流程生成。

逐文件回读核对 41,904 个文件，合计 22,566,700,537 字节，额外、缺失及散列不符均为零。原清单内的 136 个旧维护备份文件、其余 642 个空 WAL、642 个 SHM 与 1 个临时锁保留在原始来源。689 个 SQLite 库以不可变只读连接执行 integrity_check 与 foreign_key_check，均通过。已登记的 347 条缺件在最终候选中仍缺失，其中 hzdt-09 为 103、hzl10 为 174、宁波12为 70。

逐文件恢复清单在 `test-data/NetConsole/domain-evidence-01a2524b/v124-root-files.jsonl`，清单 SHA-256 为 `1eb3945842bdc7c07436baf18b21b0a7f7425b6465bdf9aa2d4e9e06eb57714c`。同目录 `v124-root-verification.json` 记录原件来源、回滚源库和缺件路径；`v124-final-root-sqlite.json` 记录逐库校验结果。原始生产备份和指纹清单继续保留。安装、正式数据根及回滚换盘验收须分别记录实际结果。
