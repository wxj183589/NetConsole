# NetConsole V2 产品与架构证据

NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。 [身份与四库](V2-INTEGER-FOUNDATION.md) · [Windows 交付](../../release/BUILD_AND_RELEASE.md)

阶段报告及 implementation-roadmap 中的双轨选项仅作历史依据。

- [全项目研发与验收台账](V2-PRODUCT-EXECUTION-MATRIX.md)：产品 R0–R3、任务依赖、34 项状态与独立验收。
- [原始架构符合性矩阵](V2-ARCHITECTURE-COMPLIANCE-MATRIX.md)：逐条原架构要求及源码、定向验证的证据范围；保留原 R0–R9 编号。
- [FIT-AP 独立实体与证据恢复 ADR](ADR-FIT-AP-ENTITY-AND-EVIDENCE.md)：B215 方案 A 候选，含签发、类型目标及恢复矩阵；待独审签收，不授权 Schema 或数据根实施。
- [C15 34 项模块迁移清单](C15-module-migration.md)：旧能力、原映射、留存入口与验收口径；不是默认切换或退役授权。

## 依赖关系

新任务沿用既有 M01–M34，引用正式 GitHub nc-v2 的准确源码和证据。阶段记录不得替代架构契约、代码、测试和真实 Windows、现场验收。

## 数据与状态

这里只放版本化文档和合成证据的说明。不得放原始现场数据、凭据、私有恢复对象或正式设备回显。区分隔离、产品默认、完整验收和退役。

## 测试与修改

同时核对新链接、目录规范和相邻证据。源码走对应测试与架构门禁，候选只留私有直到条件满足。一个版本由 GitHub 独立回读确认，不把本地构建当交付。
