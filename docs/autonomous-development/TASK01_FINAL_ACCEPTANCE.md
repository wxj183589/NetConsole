# TASK-01 最终验收

2026-12-09，离线恢复及正式启用门禁 **PASS（含逐项历史数据例外）**。NetConsole 安装版 1.5.24.0 的正式注册表已只读核实为 9 站。七个新增局点完成注册、撤回和再注册。正式安装版收据覆盖切站与设备读回，最后回到杭州 9。九站隔离启动和重启、22 个模块的 531 项离线采集解析回归均通过。现场实机验证记为 DEFERRED_NO_FIELD_ENVIRONMENT。[恢复总表](DOMAIN_DATA_RECOVERY_MASTER.md) · [离线解析回归](TASK01_PARSER_REGRESSION.md)

|范围|验收结果|未完成证据|
| --- | --- | --- |
|杭州 10|正式 76 台设备、948 项 FIT-AP；两条 AP 侧异常事件补入。另有 35 条因身份、端口或独立时标缺失而保留在原备份|39 台旧 UUID 对应 273 条接口，在当前设备中无精确 MAC 或序列号命中。10 条备份独有 LLDP 缺 Chassis ID。6 次历史地面运行的 42 个端点缺唯一映射|
|宁波 12|正式切站及独立重启均读回 100 台设备、8 个 MESH 会话、36 个 MESH 档案；994 项 FIT-AP；主库 quick_check 为 ok，外键违规 0。正式清单纳入两条空 diff|68 条历史附件待核验，含 16 条 diff、17 条 running、18 条 saved 和 17 条原始日志|
|宁波 6|正式读回 164 台设备、602 项 FIT-AP。两条旧 MESH 路径已写入同站 SHA-256 匹配的原文定位|四条列车 07 MR-CT 原文无同站文件、gzip 内容或 ZIP 成员摘要命中。7cw 已从规范 CW 档案通过安装态回放及重启复验|
|真实采集与双分辨率|安装版部分局点有窗口视口记录；离线回归 531 项通过|正式双分辨率全业务路径、Comware V5 原始版本输出、同组 AC 主备切换原文、多型号 SNMP 原始响应仍待验|

## 可复核收据

- Workspace `test-data/NetConsole/_runs/domain-recovery-1524/` 下的 `formal-installed-five-sites.json`、`formal-installed-three-ningbo-sites.json` 和 `formal-installed-ningbo12.json` 记录安装版进程及范围。宁波 12 两个进程退出码均为 0，最后读回杭州 9 的 117 台设备。
- Workspace `test-data/NetConsole/_evidence/domain-recovery-1524/` 下的 `hzl10-old-interface-identity/identity.json`、`nb12-empty-diff-reconstruction/receipt.json` 与 `nb6-mesh-relocation/receipt.json` 记录未恢复行、摘要、可重新核验的候选和回滚前镜像。
- 宁波 12 的历史引用、摘要与隔离重建详情见站级报告。杭州 10 的历史身份、LLDP、光衰及地面端点例外见安装回读记录。[宁波 12](DOMAIN_RECOVERY_SITE_LEGACY-DFD356E96EA0.md) · [杭州 10](HZ10_RUNTIME_RESTORE_ACCEPTANCE.md) · [宁波 6](DOMAIN_RECOVERY_SITE_LEGACY-0D1A8935839E.md)

## 宁波 6 号线 7cw 正式索引与回放

旧 7cw 与旧列车 07 CW 侧库保有同一批 6 月 28 日原文和 117 个会话。正式档案实际使用 files/rail_transit/mr_raw_mesh 下的独立索引，修复前登记来源为 0。按同站原文摘要及档案身份定向重建，正式索引登记 2 份来源。6 月 27 日和 28 日分库分别包含 301 和 116 个解析会话。两个分库和索引的 integrity_check 均为 ok，外键违规 0。目录和索引的 SQLite Backup API 前镜像共 352,256 字节，分别通过内存回灌和完整性检查。原文沿用既有文件。

6 月 28 日逐行对账得到 2,121 个样本和 4,340 条链路。当前解析规则排除 31 条零值占位行及无效主链快照的 11 条链路，并识别旧版遗漏的 6 条链路。旧库独有会话起于 01:51:52，其主链 LinkCnt 为零。旧库保留供复查。四条缺件均属 CT。

正式安装版 1.5.24.0 在 1920×1080 与 2560×1440 两种窗口中，从规范 CW 档案打开原文尾部，并核对 2026-06-28 01:32:47.495 的 Radio 1、ACTIVE、Peer 和原文 SHA-256。包含独立重启。同窗口调整大小后第二次定位曾超时，2560×1440 使用新进程复测通过。结束时恢复活动站 hzdt-09。按旧别名字面搜索没有单独建立第二份档案。

Workspace 收据位于 `test-data/NetConsole/_runs/domain-recovery-1524/nb6-final/` 的 `formal-7cw-rebuild.json` 与 `installed-7cw-replay-after-rebuild.json`。逐行对账为 `test-data/NetConsole/_evidence/domain-recovery-1524/nb6-07cw-20260628-reconciliation.json`。
