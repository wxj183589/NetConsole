# 数据库重建验收

**PARTIAL，2026-12-08。** 九个候选 devices.db 完成轨交 Schema v7 初始化，integrity_check 均为 ok，foreign_key_check 均为空，旧工程字段缺行均为 0。九库在 production_safe 启动及异常退出恢复后复核。杭州 9 号线候选新增 2 个设计项目、3 个版本、680 个稳定点位、870 条版本点位、2 条绑定、2 条历史和 10 条设计审计。

工具保留旧表变化告警。变化涉及 schema_metadata、AP 身份 revision 及原空表新增列；完整业务库和附件仍有未验项。完整备份中九个 devices.db 单独还原并检查成功。

本机证据目录为 `test-data/NetConsole/domain-evidence-01a2524b`。逐局点结果见 reconciliation.json、crash-recovery.json、backup-restore-devices.json 和 design-increment.json。
