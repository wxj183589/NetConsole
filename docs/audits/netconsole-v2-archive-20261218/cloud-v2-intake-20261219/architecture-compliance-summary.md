# NetConsole V2 架构符合性摘要

本摘要严格沿用接收包中的原始矩阵；它是研发证据汇总，不是整体产品验收证书。

- 30章：30 项；PARTIAL=28, UNVERIFIED=2。
- A01-A25 架构红线：25 项；PARTIAL=18, UNVERIFIED=7。
- T01-T20 验收场景：20 项；LOCAL_REQUIRED=3, PARTIAL=13, UNVERIFIED=4。
- R0-R9 路线：10 项；PARTIAL=9, UNVERIFIED=1。
- M01-M34 迁移决策：DEPRECATE=2, KEEP=6, REFACTOR=13, REUSE=13；迁移意图不等于生产切换。

## 已实现与边界

- 已有源码、隔离 API、原始 Raw/Receipt、Ground、MESH、FIT-AP、跨机轻量包和部分性能证据均按原矩阵标记；其中大量结论是 PARTIAL、合成数据或 Linux 隔离环境。
- 架构门禁 12/12 只说明对应静态/定向门禁通过，不能升级为 25 条红线、20 项场景或整体产品验收通过。
- Windows/Electron 安装态、现场设备、正式数据库、长稳性能、全线并发及正式发布仍是未验证边界。

## 源码规模与性能证据

- V2-C 6702ed01 树文件数：4407；cee2bf7b 完整源码树：4587；c72b7616 累计树：4595。
- c72b7616 相对 6702ed01： 315 files changed, 40034 insertions(+), 1263 deletions(-)。
- cee2bf7b Python 文件（src/apps）：833；Renderer Vue/TS：721。c72b7616 对应为 Python 833、Renderer 721。
- 已知性能结果限于隔离/合成或局部样本：部分查询中位数和指令步数有改善，但尾延迟、RSS、低配 Windows、现场吞吐及“生产代码精简50%”均未被接收包证明。

## 证据来源

- 原始矩阵：source-recovery/cee2bf7b/V2-ARCHITECTURE-COMPLIANCE-MATRIX.md。
- 34项台账：source-recovery/cee2bf7b/C15-module-migration.md。
