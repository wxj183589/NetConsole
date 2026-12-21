# NC-V2-PRODUCTION-RETIREMENT-PLAN — 生产代码退役计划（AR-06）

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。候选全表见 `NC-V2-PRODUCTION-RETIREMENT.csv`（PR-01..22，含路径/符号/行数/调用者/替代/前置/测试/风险/减量/证据/阶段）。方法纪律：静态无引用从不单独构成可删证明——每项均含动态引用面核查要求（相对导入注册、Router 注册、Electron 装配、字符串引用、配置驱动、插件加载）。

## 一、分类统计

| 分类 | 项数 | 代表 |
|---|---|---|
| P-RETIRE-NOW | 2 | PR-01 identity_mapping、PR-03 migration_preview（与既定禁迁移约束冲突） |
| P-MOVE-TO-TEST | 3 | PR-10 TEST 所有者、PR-17 TEST 窗口入口群、PR-18 TEST Raw 存储 |
| P-CONSOLIDATE | 6 | PR-04 预检合并、PR-07 decode 单实现、PR-08 搜索分支、PR-16 截断分离、PR-22 catalog 门禁合并、PR-06 关联 |
| P-RETIRE-AFTER-TAKEOVER | 7 | PR-06/09/11/12/14/20/21 |
| P-LEGACY-V1 | 1 | PR-13 History 旧代（V2 正式隔离） |
| P-INVESTIGATE | 4 | PR-02 watermark、PR-05 rc admission、PR-15 shadow、PR-19 E 文档 |
| P-KEEP | （见 50PCT §S5） | 分帧、Raw 回执、D11/D12 语义、安全准入 |

## 二、逐项要点（证据与前置，节选全表口径）

- **立即可退役（S1）**：PR-01（153 行，仅测试引用，E1；附加相对导入核查）、PR-03（既定约束禁止旧迁移，保留即误导）。同步退役测试 TR-01/TR-02（同批，TASK-20）。
- **移至测试层（S1–S2）**：PR-10/17/18 的共性是「生产树内仅 TEST 可达」——迁移后生产树只剩正式装配，测试夹具保留同等隔离能力（不降低测试隔离）。
- **合并类（S2）**：PR-04 与 catalog 准入的职责重叠须先画职责图再合并；PR-07 decode/verify 单实现；PR-08 随 TASK-16 下推退役旧分支；PR-16 截断与 Raw 分离（BIZ-06 连带）。
- **接管后退役（域级大头）**：PR-11 supervisor 按通道分批（Syslog/QuickPing 先行，随 TASK-05）；PR-20 数据库 UUID 读路径群随 TASK-10 四库落库；PR-12 契约随 TASK-09；PR-14 随 TASK-18 包语义；PR-21 随 TASK-13；PR-06 随 TASK-07；PR-09 随 TASK-03。
- **LEGACY-V1**：PR-13 旧两代 History 在 V2 正式产品中隔离（只读冻结代码保留于 V1 维护体系的认知下），V2 默认回归不依赖之；物理删除待迁移对账完成。
- **调查类**：PR-02/05/15/19 须先补证据（目标入口计划、RC 决策、shadow 定性、E 文档可复现性），本阶段不给删除结论。

## 三、退役执行纪律（与 AR-15 共用，详见 CO-RETIREMENT）

1. 每域一个退役单元：接管验收 → 同步删旧生产 + 旧测试 + 更新基线（TASK-27 口径）→ 回归全绿（L3 正式链测试为门）。
2. 删除前清单复核：静态导入、相对导入注册、Router、Electron 装配、字符串引用（grep 类名/路径串）、构建入口、配置键七面全过，并留复核记录。
3. 禁止大爆炸：退役按域分批，每批可独立回滚（git revert 单元=单域）。
4. 行数只报净值（新增替代代码计入），防「删 100 加 90 报 100」。
