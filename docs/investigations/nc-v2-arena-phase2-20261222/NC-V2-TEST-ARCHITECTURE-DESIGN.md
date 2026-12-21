# NC-V2-TEST-ARCHITECTURE-DESIGN — 分层测试体系设计（AR-15）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。与仓库既有规范的衔接：仓库 `AGENTS.md` 的 Change Impact L1–L4 是变更影响分级（非测试层级），不冲突、并行使用；本设计层级命名为 T-L0..T-L6 以避混淆，任务书 L0–L6 在此一一对应。

## 一、层级定义与现状盘点

| 层 | 内容 | 现状覆盖 | 执行时机 |
|---|---|---|---|
| T-L0 纯逻辑 | 解析/状态机/业务规则/键校验 | 有（collection_engine、light_pack、framing 套件，沙箱复跑过） | 每次修改 |
| T-L1 组件契约 | Repository/Service/采集组件/数据契约 | 有（主体 6,578 函数多在此层，含 TEST 变体） | 每次修改+集成 |
| T-L2 真实存储集成 | 四库/Raw-Facts/事务/索引/恢复 | 部分（foundation/windows 回环，TEST 形态为主） | 每次集成 |
| T-L3 正式 Backend 链 | 正式 Router+Service+Repository+任务准入+正式 schema | **空白**（最大缺口） | 每日/阶段 |
| T-L4 Windows Electron E2E | 正式入口：界面→任务→停止→重启读回 | 无（研发侧 PC-31 路线） | Windows 专项/发布前 |
| T-L5 安装制品集成 | Full/Portable、身份、数据根、V1/V2 共存 | 无（PC-30 BLOCKED） | 发布前 |
| T-L6 真设备/现场 | 真实设备、长稳、现场数据对账 | 无（PC-32 未启动） | 现场验收 |

执行节奏原则：不要求所有层每次提交全跑；T-L0/L1 入每次修改，T-L2 入每次集成，T-L3 每日/阶段（兼作接管验收门），T-L4/L5 发布前与 Windows 专项，T-L6 现场。

## 二、T-L3 正式链测试设计（新建，TASK-23 子件）

- 入口：以正式 `create_app` 装配（TASK-01 后形态）+ 正式 schema（TASK-10 后）+ 正式 Router，外部依赖以桩替换（设备流、fping 桩、合成 Syslog 源）；
- 断言面：任务登记→准入计数→Raw 落盘回执→Facts 可见→停止排空→重启冷读全链（对 MAP-09/06/11 链逐条）；
- 每个 BIZ 接管（TASK-05/13 等）合并条件：该 BIZ 的 T-L3 用例绿。TEST 专用接线测试（TR-05/18）在 T-L3 覆盖后退役，切换而非叠加。

## 三、T-L2 升格与规模探针

- foundation 四域契约（MAP-08）随 TASK-10 升格为正式 schema 集成测试，_test 表断言随之退役（TR-16）；
- 规模探针（TASK-23）：以计数断言替代行为断言补 F01/F03/F05/F10/F13——扫描次数、事务次数、解压次数、锁持有段（探针在旧实现上须先红、修复后绿，留红绿证据）。

## 四、与 CI 的对应（NC-AUD-061/062 联动）

现行 7 jobs 中静态门保留；`python-regression` 按 T-L0/T-L1（每次提交快集，目标分钟级）与 T-L2/T-L3（集成/夜间集）分片，75 分钟单 job 拆解（NC-AUD-062）；nc-v2 触发面补齐轻量门（TASK-26）。73 项基线排除须逐项加 owner/到期并与本分层对账（聚合门恢复条件：T-L3 建成后以正式链架构断言替代聚合排除）。

## 五、禁止事项

以 T-L0 全绿宣称正式接管；以删用例换 CI 时长；以放宽断言换通过；测试直连真实生产数据根（隔离原则 A/B 保留，见 EFFECTIVENESS §三）。
