# NC-DOCS-AUTHORITY-AUDIT — AR-20 文档权威性审计

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。清单：NC-DOCS-INVENTORY.csv（DOC-01..14）、NC-DOCS-CONFLICTS.csv（DCC-01..08）。

## 一、规模与结构

docs/ 1,748 文件、569,489 行、26.11MB；全仓 .md 1,803 个。结构：reports 460（442,885 行，77.8%）为历史报告主体；investigations 202/51,317；architecture 130/18,793（含 netconsole-v2 子集 114 文件）；research 192/9,478；archive 163/9,676；autonomous-development 161/10,947。一句话：**文档问题不是缺失，而是历史证据与现行规范同处一面且无状态标注**。

## 二、权威性裁决（单主题单权威）

| 主题 | 当前权威 | 历史/重复源 | 处置 |
|---|---|---|---|
| V2 架构与接管 | docs/architecture/netconsole-v2/（B/C/D/E + 执行矩阵） | docs/ARCHITECTURE.md、DESKTOP.md、RUNTIME.md 等根级 | KEEP netconsole-v2；根级逐主题裁决（DOC-03/04/05，CONSOLIDATE） |
| 数据根 | AGENTS.md Authority 表（V1 叙述） | ARCHITECTURE.md 的 D:\NetConsoleData 段（DCC-01） | V2 根叙述入 V2 权威集，V1 叙述留 V1 面 |
| 接口/存储 | netconsole-v2 C/D 系列 | ADR-storage、LEGACY_* 清单 | LEGACY 类转历史证据标注 |
| 测试与验收 | docs/testing/ + 二阶段设计 | development/ 内测试叙述 | 合并（DOC-12） |
| 发布 | docs/release/（HZ9/10） | BUILD_AND_RELEASE 引用链 | V1 证据保留；V2 发布规范另立（MIG-04） |
| 进度台账 | V2-PRODUCT-EXECUTION-MATRIX（基线内有效） | autonomous-development 过程记录 | 矩阵随 TASK 更新（DCC-04） |

## 三、真实性抽样结论（E1/E3 分开）

- 已证一致：执行矩阵 34 模块状态与代码调用链复核一致（二阶段）；E 系列测量文档自标合成边界（诚实）。
- 已证不一致：ARCHITECTURE.md 数据根（DCC-01）；CHANGELOG 无 V2 版本线（DCC-03，与 version.py 1.5.29 一致——文档与代码一致地「旧」）。
- 待核（E3）：ARCHITECTURE_EXCEPTIONS 73 条目路径存在性（DCC-02）、文档内命令全量核（DCC-08）、Mermaid 图与实现逐图核（DOC-14）。全量逐条核成本过高，设计为脚本化路径存在性检查（工具化后列入 CI Docs guards 扩展面）。
- 历史报告（reports/）按基线语义保留：以现行实现倒推历史报告「错误」不成立（DCC-07），仅加索引注记。

## 四、面向 V2 的最小权威集合（与 TARGET-STRUCTURE 共用）

产品范围、总体架构、四库与整数身份、统一采集、Raw/Facts 分层、无人值守与回放、轻量包与复制、Windows 运行环境、性能基准（BENCHMARK-PLAN)、测试与验收（TEST-ARCHITECTURE)、研发规范（瘦身 AGENTS)、构建与发布、用户手册、任务台账、历史证据索引——现状覆盖度：前三者与台账有现行权威，运行环境/基准/验收三者须以二阶段设计文档充实（已有设计件，待落码后转正），其余多为继承+更新而非新建。
