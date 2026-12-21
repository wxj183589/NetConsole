# NC-V2-ARENA-EXECUTIVE-SUMMARY — NetConsole V2 独立审计执行摘要

## 1. 审计基线

| 项 | 值 |
|---|---|
| nc-v2（被审） | `0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`（2026-12-22） |
| main（V1 对照） | `4d2b03bef19eaa476711da0f7b3634a4dbea523f` |
| merge-base | `997037d270301037cef49354e115b9f97dfe5dd4` |
| 分歧规模 | nc-v2 独有 722 提交；生产 Python 895 文件 394,071 行；相对 main 新增 531 文件、修改 245、删除 0，净增 118,059 行 |
| 远程复核 | 审计期间远程 `nc-v2` 尖端与基线一致，未混入更新后提交 |

## 2. 覆盖范围

代码级全量静态审计：Electron/FastAPI 正式入口、数据根与四库布局、整数身份与 UUID 契约、统一采集引擎与各业务正式链、JobCenter 任务运行时、Raw/归档、任务与历史查询、前端轮询模型、打包身份与 CI。并以合成数据库沙箱实测 `EXPLAIN QUERY PLAN`、以 Linux 沙箱运行 4 个纯逻辑测试套件（92 项全过，仅证明逻辑形态）。

## 3. 未覆盖原因

仅有 GitHub 访问权：ROG 本地目录合规、Windows Electron 真机、真实设备、断电恢复、低配长稳均不可见、不可执行（NC-AUD-063 登记为覆盖缺口）。本报告不声称任何未测量的性能数字。

## 4. 风险等级分布（43 条去重后发现）

| 等级 | 数量 | Finding |
|---|---|---|
| P0 | 3 | NC-AUD-001、003、010 |
| P1 | 18 | 002、004、005、011、012、013、014、016、020、021、022、024、026、040、050、060、061、070 |
| P2 | 20 | 其余 ARCH/COLLECTION/PERF/DATA-SAFETY/CODE-SIZE 项 |
| P3 | 2 | NC-AUD-031、063 |

## 5. 证据等级分布

E1（代码+调用链直证）36 条；E2（明确风险、依赖运行条件）5 条；E3（静态推断）1 条；E4（不可访问/覆盖缺口）1 条。

## 6. 去重说明

初筛 47 条，合并同根因 4 组（F03/F10 的 Raw 全树扫描并入 NC-AUD-020；F07/F13 并入 NC-AUD-022 的双路径结论；F04/F12 的预算语义合并为 NC-AUD-010 + NC-AUD-016 分述；双身份的契约层与主键层拆分为 NC-AUD-002/003），最终 43 条唯一 Finding。

## 7. 最重要的 10 项发现

1. **NC-AUD-001（P0）打包产品无 V2 正式入口**：`persistent-catalog-launch.mjs:11-16` 默认走 legacy；V2 持久目录仅开发态可选、打包态阻断，后端对 V2 数据根一律拒绝正式 Desktop。当前不存在可安装的 V2 正式桌面产品。
2. **NC-AUD-003（P0）正式业务主键仍是 `device_uuid` TEXT**：`database.py:458-460` 起全仓 3,590 处引用；整数身份仅在 TEST/开发态生效。G4 目标在正式库未落地，UUID 数据持续积累将关闭改造窗口。
3. **NC-AUD-010（P0）无全局并发预算**：V2 引擎信号量为实例级（默认 2），正式 JobCenter 每任务直启子进程无上限，18 个服务各自建池。实际并发 = 各池上限之和，无上界可证——V1 卡死类风险的结构条件完整保留。
4. **NC-AUD-011（P1）统一采集引擎仅 TEST 接线**：`backend/api/main.py:501-512` 门禁要求 TEST + disabled 模式；`MeshLinkV2Capture`、`SwitchLldpV2Port` 在生产代码零构造，正式采集仍走旧链。G1 未达成。
5. **NC-AUD-012（P1）持久 Catalog 与写入互斥**：`v2_persistent_catalog.py:112-155` 要求无 journal 且回滚格式，采集事务期间目录必不可读；无快照/租约语义，并行与实时可见性目标互相冲突。
6. **NC-AUD-020（P1）Raw 保存全树扫描 + 全局锁串行**：`raw_capture.py:285-330` 每次保存 2–3 次全树 `rglob+stat+SHA256` 且在全局锁内，签名每次写入后变化使缓存永不命中。V1 F03/F10 在 V2 代码中完整复现，数据量越大越慢。
7. **NC-AUD-021（P1）每进度事件一次「全量读+写事务」**：`task_application_service.py:1121-1140` 对每个事件先整任务读（含结果校验）再 `BEGIN IMMEDIATE` 写；30 秒采样仅对同 payload 命中。V1 F05 复现并被 F13 放大。
8. **NC-AUD-022（P1）任务列表逐行解压+重算哈希**：`task_repository.py:1127-1158` 的 `list_filtered` 对每行查结果、解压、验 SHA，blob 行还绕过验证缓存；新 `query_service` 路径已修但双路径并存，正式 `/tasks` 与 WS 快照（≤200 个含完整 result）仍走慢路径。
9. **NC-AUD-002（P1）双身份体系并存**：B01 UUID 契约（`v2_identity_contract.py:45-122`）驱动采集引擎，与整数 foundation 并行，同一观察双键标识，与 G4 直接冲突。
10. **NC-AUD-040（P1）无千万级规模证据**：最大合成夹具为每 MR 2,500 快照、E24 为 12 万事件；旧版参考规模（心跳约 1,128 万、时间线约 1,149 万行、总量约 23.45 GB）与现行查询路径（NC-AUD-024/029/030）的交叉点无基准覆盖。

## 8. 主要架构偏差（与既定目标对照）

- 目标四库（Static/Dynamic/Tasks/History）仅以 TEST schema v3 与影子实现存在；正式产品仍为 devices.db、tasks.db、mesh catalog、每 MR mesh 库等多库分散布局（NC-AUD-004）。TEST 夹具上限（样本地 8/128、超时恒 1000ms）被写进正式候选 History 的 CHECK 约束（NC-AUD-005）。
- 紧凑整数身份仅存在于 `_runs` TEST 作用域与开发态持久目录；`IntegerSite._scoped()` 仍强制 TEST 运行时（NC-AUD-003）。
- 正式数据根推荐值与注册表键仍为 V1 语义（`D:\NetConsoleData`、`SOFTWARE\NetConsole\DataRoot`），V2 共存隔离停留在未接线的 RC 身份契约上（NC-AUD-006、060）。
- 版本未分叉：`APP_VERSION=1.5.29`、appId 与 V1 相同（`core/version.py:5`）。

## 9. 业务接管缺口（34 模块，研发矩阵口径 + 代码复核）

状态分布：PARTIAL 16、ISOLATED 5（M08/M11/M12/M13/M16）、NOT_STARTED 11、BLOCKED 1（M34）、PASS_WITH_EVIDENCE_CAVEATS 1（M33）。按本报告 L0–L6：正式接管完成（L5/L6）为 **0**；最高为 L4 片段（PC-13/PC-14 等 PARTIAL 中已有正式入口局部接线者）。关键缺口：Syslog/QuickPing/Heartbeat 均为 ISOLATED（正式默认仍旧链）；FIT-AP 设备链路未闭合（M07）；SSH 终端、Netconfig、文件/SFTP、网络工具、本机流量、本地网络服务、系统配置/升级、运行维护等 11 个模块 V2 未启动。详见 `NC-V2-FUNCTION-GAP-001.md`。

## 10. V1 十三项缺陷在 V2 中的结果

仍存在/高风险：F01（Raw 全树扫描，NC-AUD-020/017）、F03（重复扫描校验，NC-AUD-020）、F04（无全局预算，NC-AUD-010）、F06（WS 触发全量 REST，NC-AUD-023）、F07（快照含完整结果，NC-AUD-022）、F10（归档双遍遍历+逐文件 SHA）、F12（并发语义多轨，NC-AUD-010/016）。部分缓解：F02、F05、F08、F11、F13（新旧双路径）。待逐链确认：F09（取消收敛上界，NC-AUD-016，E2）。**十三项中无一项可判定为「已在正式链关闭」。**

## 11. 精简潜力（口径结论）

生产相关代码约 58.7 万行（Python 394,071 + Renderer 约 106,708 + Electron 约 19,670 + scripts 67,215）；nc-v2 相对 main 净增 11.8 万行、删除 0。研发治理口径（E03）原 475,710 行、目标 237,855 行、仍差 262,035 行。审计分类：S1 可直接合并/删除约数千行（仅测试引用的生产模块、重复 decode 实现）；S2 随业务接管分域删除旧链（占大头）；S3 需重构（巨型模块、双任务运行时）；S4 高兼容风险勿动；S5 必须保留。在 G2 完成前删除旧链等于删除正式产品功能。详见 `NC-V2-CODE-SIZE-AUDIT-001.md`。

## 12. RC1 阻塞项

阻塞条件（delivery_blocker=是，共 18 条含口径变体；硬阻塞以 CSV 原字段为准）：NC-AUD-001（产品形态）、002/003（身份）、004/005（四库与 TEST 上限）、010/011/012（预算/接线/读写互斥）、013（正式链逐条落盘）、020/021/022（性能三放大器，RC1 性能门）、026（批内存）、040（规模基准）、050（轻量包语义）、060（版本/身份分叉）、061（CI 证据）、070（基线口径）。与研发矩阵 RC1 定义对照（PC-10/11/12/15 进入真实 Electron 等）：矩阵自述「目前未完成桌面启动或测试安装包验收」，与审计结论一致。

## 13. 立即执行任务（R0，9 项）

NC-AUD-001 产品形态决策与打包接线、NC-AUD-002 冻结新增 UUID 键、NC-AUD-003 整数主键迁移立项、NC-AUD-010 全局预算权威、NC-AUD-011 统一引擎正式接线（先 Syslog+QuickPing 双通道）、NC-AUD-012 读写共存语义、NC-AUD-020 Raw 台账化、NC-AUD-021 事件批量落盘、NC-AUD-022 任务列表单实现收敛。详见修复计划。

## 14. 暂缓任务

多机增量同步与自动合并（既定暂缓，NC-AUD-050 只做冻结语义）、跨源车辆质量模型 M34（BLOCKED，待现场数据）、旧链删除（S2，随接管逐域执行）、巨型模块拆分（S3，须测试护栏前置）、OFFSET 深页优化（R2）、主进程同步 IO 规则（R3）。

## 15. 需要 Windows 或现场验证的事项

Windows 真机：Electron 打包启动、安装/卸载/共存矩阵、NTFS 持久目录句柄与回执、真实 fping/设备互通、Excel/WPS 原生打开、4C/8GiB 与 2C/4GiB 低配 8/24/72h 长稳、断电恢复。现场：杭9/杭10 同类局点的真实采集对账（PC-32，矩阵状态 NOT_STARTED）。以上均须以固定 SHA 制品留证，Linux/合成证据不替代。

## 16. 全部报告索引

见 `NC-V2-ARENA-AUDIT-INDEX.md`（14 项交付文件清单）。结构化证据以 `NC-V2-ARENA-FINDINGS.csv`（43 条）为准；修复顺序以 `NC-V2-ARENA-REMEDIATION-PLAN.md` 为准。
