# NetConsole V2｜D20-PRE 独立核证交付索引

2026-12-31（UTC+08）。这是第六阶段前置设计与证据核证，**不是 D20 Product 实际验收**。

## 状态

- D20-PRE-01：PASS（唯一推荐和风险裁决）。A：局点内共享整数实体登记＋普通设备/FIT-AP 独立业务表＋严格类型上下文校验。拒绝两张表独立自增后共享裸整数，也不采用独立编号的 typed target 作为主体架构。
- D20-PRE-02：PASS（既有脱敏输入适配设计），PARTIAL（真实历史关系），UNKNOWN 不消除。杭9普通117/AP683、杭10普通76/AP950，AC归属既有证据；AP 地址/source/组织区段不能臆造。9001 AP缺AC关系，站点级 SYSLOG NULL 合法。
- D20-PRE-03：PASS（引用矩阵与风险核证）；新跨库契约需 ROG 冻结，实际生产实现 NOT VERIFIED。
- D20-PRE-04：PASS（40份 Golden 的 Git blob 与 manifest 校验、接入矩阵）；G0=19，G1=21，G2=0。无新真实样本，无重复全量 D13 或 Parser 运行。
- D20：**WAIT_ROG_PRODUCT_EVIDENCE / NOT VERIFIED**。不执行 Product 采集、不建立新库、不授予 G2，不修改正式数据。

## Git 基准及证据范围

正式基准：cc3063967381ad9603ef76c0c6391deb5fa0f115（初次及收口前 GitHub 远端读回）。CW W314–318 与 W319–324 固定两个提交，33份设计文档字节摘录索引；上一轮36项 SHA 清单重新逐 blob 匹配通过，不再访问原始数据库、报文或 E:/1。D13 的 9693 结果引用历史已交付证据而非重跑。上一阶段 Dot 基线 d86cf8040734bf9f3c228eec638491f8c60eccb3。专用分支 dot/v2-d20-pre-fit-ap-identity 从该证据提交派生，不向 nc-v2 合并。

| 文件 | 用途 |
|---|---|
| [身份裁决](D20-PRE-IDENTITY-ARCHITECTURE-DECISION.md) | A/B/C 完整比较、ER、约束、公共契约决议 |
| [四库身份引用矩阵](D20-PRE-FOUR-STORE-REFERENCE-MATRIX.md) | 各领域键、跨文件约束、任务和证据绑定、负例 |
| [D18 语义约束](D20-PRE-D18-SEMANTIC-CONSTRAINTS.md) | MR/MESH 原事实、UNKNOWN、反例与 Product 边界 |
| [D19 Golden 接入矩阵](D20-PRE-D19-GOLDEN-INTEGRATION-MATRIX.md) | 40样本逐条、适配路径、Expected/unknown/限制及四库验收 |
| [ROG 实施验收清单](D20-PRE-ROG-IMPLEMENTATION-ACCEPTANCE.md) | 分阶段实施、测试断言、数据安全及 G2 门槛 |
| [输入来源及字节索引](D20-PRE-INPUT-EVIDENCE.json) | 固定 Git commit/blob 与 SHA256、当前基线差异 |
| [本次完整 SHA-256](SHA256SUMS.txt) | 所有交付文件的原始 UTF-8 LF 字节摘要（清单不自哈希） |

## 关键 UNKNOWN

历史设备名/地址无法推断真实设备，历史 Radio、AC 归属时点、拓扑和站点信息不齐；D18 杭10 244343空原因 unresolved、杭9 1349 ambiguous、917630 matched 尚不能证明历史拓扑。AC 原始命令与真实 RFC5424 证据不足，现有 G0/G1 不能宣称覆盖新身份模型实际 Product 四库持久化。旧 Facts 兼容已在 D13 受限核证，真实 Product 冷读仍待 ROG。所有 UNKNOWN 原样保留。

ROG 冻结公共契约后，在隔离 VLAB 实际建库、正式 GUI/Owner/Scheduler 运行并记录 Raw/Tasks/Facts/Current/History、停止、新进程冷读、资源释放及失败恢复证据，才能安排 D20 独立复核。报告不授权生产改动或数据根重建。
