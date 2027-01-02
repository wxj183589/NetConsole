# 第四轮复核 · 01 基线与证据审查

## 1. 基线身份复核（2026-12-22 复测）

| 项 | 第三轮 01 文档（原文） | 复核实测 | 判定 |
|---|---|---|---|
| 远程 nc-v2 HEAD | `cbb259d` | `afb4e33f866e70e963058b13e3810924080b378a`（00:50 合并 `da35b086`） | **已过期**（E1，已修正登记） |
| 与 HEAD 差距 | 0 / 3585 | 0 / 3593；merge-base 仍为 `c3db7c0` | 关系不变，数字更新 |
| 净树差异 | 18 文件 +1801/−28 | **28 文件 +2635/−111** | 更新（01 §5 已改） |
| 新增差异域 | Catalog/Static/交换机 TEST | 增：`v2_persistent_quick_ping_facts.py`（application 与 repositories 各一）、QP raw/runner、心跳 reopen（`electron_integer_heartbeat.py`/`heartbeat_v2.py` 修改）、`direct_sql_access.yaml` | 仍全部在整数 TEST/Persistent 域，核心结论不变 |
| 产品版本 | v1.5.29 | 两端一致 | ✅ |

关键判断保持成立：`c3db7c0` 是远程正式分支的直接祖先，前两轮+第三轮结论基于
正式主线真实提交；远程增量均为 TEST 域补充（QP Facts 写独立 History 的登记
提交、Heartbeat 只读重开等），不改变默认发行链与 68 项能力状态（02 §9 已按逐行计数纠正，原 54 项系计数错误，见 06 复核 R-13）。但远程当日
两次前进（00:43、00:50）证明：**T00 必须定义为「冻结到具体 SHA」的一次性动作，
基线文档的数字只是快照**。建议 T00 规程：同步时以 `git log -1 FETCH_HEAD` SHA
为准写进任务单，复跑 06-§1 的 43/80/29 基线，结果低于基线即阻断分配。

## 2. 代码证据抽样核验（独立复测，非自洽检查）

对第三轮 02 文档引用行号抽样 12 处当场复测，**全部属实、零漂移**：

`database.py:459-460`（INTEGER PK+device_uuid）、`paths.py:169,175-179`、
`v2_integer_identity.py:15`（encode_id）、`:32`（SourceDeviceKey）、
`quick_ping.py:343`（QuickPingService）、`supervisor.py:109`、
`syslog_runtime.py:1313`（SyslogUdpReceiver）、`trackside_ap_business.py:70`
（30 分钟窗常量）、`groundUnattendedLabels.ts:81`（来源 IP 标签）、
`ground_unattended_router.py:1051`（event_category 四档）、
`ground_unattended_repository.py:6580`（busy_timeout=10000）、
`quick_ping.py:1124-1125`（保留期 profile 注释）。

负面证据复核（「不存在」类声明）：`dim_*` 表、运行片段、容量估算器 UI、
TypedArray/OffscreenCanvas、zstandard 依赖——grep 均为零，与第三轮一致。
DZ 类行号依赖远程树的部分（如 integer trackside switch）复核时远程文件
未同步到工作树，只能以 `git show FETCH_HEAD:` 核对存在性，已在 01 §5 登记口径。

## 3. 规范与历史的可追溯性

| 基准 | 第三轮登记 | 复核判定 |
|---|---|---|
| 详细规范 MD SHA | `2b16a400…3398f` 与矩阵 `:150` 一致 | ✅ 复测 sha256 一致 |
| 轨旁 AP 业务规范 | 16 节、12 列判定 | ✅ 与 02-BIZ-03 行号证据互证 |
| 符合性矩阵滚动至 12-20 | 作线索不采信 | ✅ 用法正确；矩阵中个别「22 项通过」等登记未在本轮复跑，仍属 C 级证据，路线图未据此升级状态 |
| 执行台账 PC 分工 | 05 文档已对齐 A~F+W | ✅ 但 PC↔T 对照缺失（00 文档已登记缺口，建议 T01 时补进台账或 07 附表） |
| C15 M01~M34 | 02 §8 摘要 | ✅ 与 C15 原文「无一完成默认生产切换」一致 |
| B/C/D/E 系列（10/14/32/24 份） | 01 文档清单 | ✅ 文件数复测一致（87 md + json）；E 系列「未设默认」口径保留正确 |
| NC-FIELD-013~019/068/069 | 判 UNVERIFIED/无记录 | ✅ 复核无新增证据，维持（02 文档细化） |

## 4. 证据等级纪律复核

第三轮 06 文档的 A/B/C/D 分级与「跨层不升级」规则执行一致，未发现把
C 级登记升为 DONE 的行（BIZ-05/BIZ-13 两个 DONE 均有代码+在产证据，
以 Legacy 正式口径判定并已注明）。唯一需注意的口径风险：02 统计「DONE 2」
若被引用为 V2 接管完成度会产生误读——00 复核已要求引用时注明 Legacy 口径。
本复核登记口径；02 §9 总数已在 PR #144 第三次最小修正中按逐行计数纠正为 68 项（DONE 2 的 Legacy 口径不变，见 06 复核 R-08 更新与 R-13）。
