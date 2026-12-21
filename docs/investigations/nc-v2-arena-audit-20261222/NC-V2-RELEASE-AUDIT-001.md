# NC-V2-RELEASE-AUDIT-001 — 发布与交付门禁审计

基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。分级口径：开发体验版（dev 窗口）→ 采集内部体验版（TEST 接线）→ RC1（核心采集）→ RC2（完整业务）→ RC3（现场候选）→ 正式发布。研发矩阵（第 81–83 行）对 RC1/RC2/RC3 的自述定义为：RC1=PC-10/11/12/15 进入真实 Electron 且 PC-14 可启停归档、失败不冒充完成；RC2=PC-13/PC-20/PC-22 基础回传 + Full Installer/Portable；RC3=同一制品验 PC-30/31 + 现场 PC-32。矩阵自述「目前未完成桌面启动或测试安装包验收」——与本审计结论一致并予确认。

## 一、版本与应用身份未分叉（NC-AUD-060，P1/E1）

`core/version.py:5` `APP_VERSION=1.5.29`；`apps/desktop_electron/package.json` productName 含 v1.5.29、appId `com.loveok.netconsole` 与 V1 相同；打包身份与数据根（NC-AUD-001/006）未接线，RC 身份文件独立但 `buildEnabled=false` 且后端桩恒退 78。tags 止于 v1.5.12。结论：当前无可分发的 V2 制品形态；同版本同 appId 安装必然覆盖/互斥。RC1 立项时须一次性切换：1.6.x RC 版本源、V2 独立 appId/注册表键/数据根进入真实 builder、安装/卸载/共存矩阵为构建门。

## 二、CI 不覆盖 nc-v2 直推（NC-AUD-061，P1/E1）

`.github/workflows/engineering-hardening.yml:3-9` 的 `on.push.branches` 仅 `main`；`gh run list --branch nc-v2` 为空（直推无运行记录）。聚合架构门（73 项发现 + 2 项聚合测试）由 `config/ci/baseline_failures.yaml` 精确排除——排除策略本身严格（无通配符、新增发现 FAIL），但被豁免的正是全仓架构总门，且基线无到期日/owner。近期 main 运行多为 failure/cancelled。结论：**「CI 通过」不能为 V2 的任何结论背书**；本报告全部结论均基于固定基线代码直读，不引用 CI 状态。

## 三、全量回归预算畸高（NC-AUD-062，P2/E1）

`python-regression` job timeout 75 分钟（注释自述优化前近 42 分钟），7 jobs 中其余门为静态检查类；`concurrency.cancel-in-progress=true` 使连推时旧运行被取消，failure 与 cancelled 在流上难区分。建议：套件分片并行目标 <15 分钟；取消策略限定；每次运行结论（pass/fail/cancelled）进入发版证据清单。

## 四、分级判定（当前可达层级仅前两级）

| 层级 | 定义 | 当前状态 | 证据 |
|---|---|---|---|
| 开发体验版 | dev catalog 窗口跑通持久 Static 只读 + 整数 TEST 链 | **可达（研发内部）** | NC-AUD-001 的可选标志路径；沙箱纯逻辑测试通过 |
| 采集内部体验版 | TEST 接线采集（Syslog/QuickPing/Heartbeat 隔离链）以独立数据根分发内部 | **条件可达** | PC-10/11/12 ISOLATED；需 NC-AUD-060 身份接线与 NC-AUD-006 双装验证后才可外发 |
| RC1 | 核心采集进入真实 Electron 正式装配 + 内部包 | **未达** | 矩阵自述未完成桌面启动/安装包验收；阻塞项见执行摘要 §12 |
| RC2 | 完整业务（PC-13/20/22 等）+ 双形态安装包 | **未达** | M34 BLOCKED、PC-22 自动补偿明确不开放、PC-30 BLOCKED |
| 正式发布 | RC3 + 现场 PC-32 长期验收 | **未达** | PC-32 NOT_STARTED |

防误读声明：dev 窗口与 TEST 窗口的跑通不得记为 RC1 证据；矩阵原文对此已有明确克制（「桌面 TEST 不要求 Authenticode」是内部包豁免，非正式门豁免），本报告维持该区分。Workspace 本地合规（NC-AUD-063，E4）须由研发方在 RC 报告中附检查输出，本审计不持立场。

## 五、RC1 前置门清单（与修复计划 R0/R1 对齐）

1. NC-AUD-001 产品形态 + packaged 接线（干净 Windows 安装包冒烟留证）；
2. NC-AUD-060 版本/appId/根分叉 + 双装矩阵留证；
3. NC-AUD-011 Syslog+QuickPing 双通道正式接线（Raw 对齐 + 排空证据）；
4. NC-AUD-010 全局预算权威（超限拒绝可观测）；
5. NC-AUD-020/021/022 夹具探针（扫描次数/事件次数/列表解压次数断言）；
6. NC-AUD-050 轻量包语义冻结 + 往返对账；
7. NC-AUD-061 nc-v2 轻量门 + 73 项基线加 owner/里程碑；
8. NC-AUD-040 S1 基准通过（规模档）。

以上任一未关，RC1 名义不成立；降级为「采集内部体验版」须在制品与文档中明示，不得沿用 RC1 命名。
