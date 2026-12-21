# NC-V2-FUNCTION-GAP-001 — 业务接管矩阵（main 基线 × nc-v2 实现）

基线：`main@4d2b03bef19eaa476711da0f7b3634a4dbea523f`（V1 功能全集）× `nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`（V2 实现）。状态列取 `docs/architecture/netconsole-v2/V2-PRODUCT-EXECUTION-MATRIX.md`（M01–M34，第 95–128 行）与 PC 行（第 30–44 行）原样；接管等级 L0–L6 由本审计按代码调用链复核（定义见 INDEX）。L 级与矩阵状态的对应：ISOLATED≈L2；PARTIAL 介于 L3–L4（逐项标注）；NOT_STARTED（V2 未启动，旧功能保留）≈L1；BLOCKED≈L1/L2 有硬阻塞。**无一模块达到 L5/L6（正式接线 + Windows/现场完整验收）。**

## M01–M34 接管矩阵

| 模块 | 矩阵状态 | 审计 L 级 | 优先 | 缺口要点（代码证据） |
|---|---|---|---|---|
| M01 设备管理与设备档案 | PARTIAL | L3 | P1 | Static 与详情局部可读；列表/版本/历史回查未逐项对账；正式主键仍 `device_uuid`（NC-AUD-003） |
| M02 设备采集/批量诊断 | PARTIAL | L3 | P0 | 隔离批量诊断/LLDP 分支存在；一般批量响应先落 Raw 未在正式链证成（NC-AUD-013） |
| M03 SSH/Telnet 终端 | NOT_STARTED | L1 | P1 | V2 未接管；旧终端保留 |
| M04 组织、线路拓扑 | PARTIAL | L3 | P0 | 底座相邻；稳定身份口径未全量切换（NC-AUD-002/003） |
| M05 轨道基础资料、关系 | PARTIAL | L3 | P0 | 轻量包 name-only 语义不足（NC-AUD-050） |
| M06 AP 布点与工程设计 | NOT_STARTED | L1 | P1 | 旧布点保留；真实导入与多解未验 |
| M07 AC 管理和 FIT-AP 资源 | PARTIAL | L3 | P0 | 主表同次分组已修；FIT-AP 设备链路未闭合（NC-AUD-026 批驻留） |
| M08 AC MESH Link | ISOLATED | L2 | P1 | 手动/常驻 worker 隔离可运行；采集钟/设备钟同刻冲突未复核 |
| M09 轨旁 AP 业务与光衰 | PARTIAL | L3 | P0 | 12 列与定向证据有；真实默认仍未验；受信 Raw 未接入登记 Worker |
| M10 无人值守生命周期 | PARTIAL | L3 | P0 | STOP 与归档分证据；全源/停机/冷恢复未闭环（NC-AUD-019） |
| M11 Quick Ping | ISOLATED | L2 | P0 | 真实 fping 已验回环；新回执未接 Windows 产品；锁内 DB/线性扫（NC-AUD-017） |
| M12 Heartbeat | ISOLATED | L2 | P0 | 本机回环隔离链通；异常 WAL 冷恢复无真实证据 |
| M13 Syslog | ISOLATED | L2 | P0 | TEST UDP 原件保全；正式双协议/归档/重启未验收（NC-AUD-014/015） |
| M14 历史归档/回放 | PARTIAL | L3 | P0 | TEST 只读已验；正式 History V2 界面与导出未验；排序/深页问题（NC-AUD-029/030） |
| M15 车载 MR 在线/离线会话 | PARTIAL | L3 | P0 | 原始响应与时间证据有；真实会话重建未收口 |
| M16 MR 原始 MESH 日志 | ISOLATED | L2 | P0 | repeat 片段与归档证据有；持续采集与重建未接管 |
| M17 车辆主备映射与在线信息 | PARTIAL | L3 | P2 | 主备隔离相邻证据；跨源归属与历史对账未验 |
| M18 通信质量模型 | PARTIAL | L3 | P1 | 物理 AP/RSSI 证据 ≠ 车辆综合评价 |
| M19 任务中心、队列与结果 | PARTIAL | L3 | P0 | 双路径并存（NC-AUD-022）；生命周期/安全补偿未闭环（NC-AUD-019） |
| M20 多局点/导入导出 | PARTIAL | L3 | P0 | 隔离 A→B→A 有据；正式多机接力未验（NC-AUD-050/052） |
| M21 配置采集/Netconfig | NOT_STARTED | L1 | P1 | 旧 Netconfig 保留；原始采集与归档链未画 |
| M22 文件管理、SFTP 与诊断导出 | NOT_STARTED | L1 | P1 | 旧 SFTP/导出保留；限额/续传/原件保护未规划落地 |
| M23 轨旁报表、Excel/WPS | PARTIAL | L3 | P1 | XLSX 同序 12 列已生成重开；原生 Excel/WPS 未验 |
| M24 网络工具、计算与扫描 | NOT_STARTED | L1 | P2 | 旧工具保留 |
| M25 本机流量工具 | NOT_STARTED | L1 | P2 | 旧工具保留 |
| M26 本地网络服务 | NOT_STARTED | L1 | P2 | 旧服务保留；生命周期/资源边界待盘 |
| M27 系统配置、版型与升级 | NOT_STARTED | L1 | P1 | 旧版型升级保留；V2 安装/回滚规则未固定（NC-AUD-060） |
| M28 运行维护与诊断 | NOT_STARTED | L1 | P1 | 旧维护诊断保留；资源采样未按制品验证 |
| M29 库升级及回滚 | PARTIAL | L3 | P0 | 只读隔离底座有；正式升级/回滚未证（见数据安全专项） |
| M30 命令参考与业务日志 | NOT_STARTED | L1 | P2 | 旧实现保留 |
| M31 系统工具目录 | NOT_STARTED | L1 | P2 | 旧目录保留 |
| M32 独立旧 Syslog 工作区 | PARTIAL | L3 | P2 | 旧深链跳转继续；禁默认重建单独工作区 |
| M33 历史远端执行 Agent | PASS_WITH_EVIDENCE_CAVEATS | L5* | P2 | *仅「不新增远端运行」的禁用边界有据；不构成正向功能接管 |
| M34 完整跨源通信质量模型 | BLOCKED | L1 | P1 | 无跨源车辆质量端到端；待稳定车辆/AP/区间/时标/血缘 |

分布：PARTIAL 16、ISOLATED 5、NOT_STARTED 11、BLOCKED 1、PASS_WITH_EVIDENCE_CAVEATS 1。代码复核无异议；补充判定：所有 PARTIAL 的共同形态是「隔离/相邻底座有据、正式默认链未切换」，故最高 L3（M33 禁用边界除外）。

## PC 层（产品化门）状态

| 项 | 内容 | 状态 | 审计备注 |
|---|---|---|---|
| PC-00 | Git、架构与台账 | PARTIAL | L4 未通过（矩阵自述 ROG 中转未行） |
| PC-01 | 数据分层、身份与旧依赖 | PARTIAL | 四库/整数身份未入正式（NC-AUD-003/004） |
| PC-10 | Windows Syslog | ISOLATED | 正式启动/归档/重启未验收（NC-AUD-014） |
| PC-11 | Quick Ping | ISOLATED | 新回执未接入 Windows 产品 |
| PC-12 | Heartbeat/基础采集 | ISOLATED | 尚非默认 |
| PC-13 | 轨旁 AP/AC | PARTIAL | 真实默认仍未验 |
| PC-14 | 地面无人值守 | PARTIAL | 全源 Windows 正式链未验 |
| PC-15 | 统一采集引擎 | PARTIAL | 局部接入；单业务逐个评估默认未完成（NC-AUD-011） |
| PC-20 | 历史时轴 | PARTIAL | 全源/低配未验（NC-AUD-040） |
| PC-21 | MR/MESH 与车辆质量 | PARTIAL | 工程时钟与原生界面未验 |
| PC-22 | 多机身份与安全续补 | BLOCKED | 高级自动补偿明确不开放；基础回传 RC2（NC-AUD-050） |
| PC-23 | 性能与代码治理 | PARTIAL | 减半与 100× 非首包门槛（矩阵自述）；本审计 NC-AUD-070 口径门 |
| PC-30 | Windows 制品/安装/升级/回滚 | BLOCKED | 现有包装不满足旧版安全共存（NC-AUD-001/060） |
| PC-31 | Electron 与低配长稳 | BLOCKED | 4C/8GiB、2C/4GiB、8/24/72h 均未验 |
| PC-32 | 真设备、局点长期验收 | NOT_STARTED | 无本期授权，不接现场 |

## 优先序解读

- P0 未闭环（M02/M04/M05/M07/M09/M10/M11/M12/M13/M14/M15/M16/M19/M20/M29）:全部停留在 L2/L3，构成 RC1/RC2 的实质工作量，不是版本发布后优化项。
- 建议批准顺序（与数据安全/发布专项一致）：先 NC-AUD-001 产品形态与 NC-AUD-003/002 身份收敛（解冻 PC-01/PC-30），再 PC-10/11/12/15 双通道灰度（L2→L4），M14/M19/M29 随四库与任务单实现收敛，PC-20 规模基准（NC-AUD-040）后才允诺历史类时延。
- NOT_STARTED 的 11 个模块（M03/M06/M21/M22/M24–M28/M30/M31）在正式产品中仍由 V1 代码承担——对外口径必须表述为「V1 继承功能」，不得计入 V2 接管完成度。
