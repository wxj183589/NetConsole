# 数据库重建验收

**PARTIAL，2026-12-08。** 九个候选 devices.db 完成轨交 Schema v7 初始化，integrity_check 均为 ok，foreign_key_check 均为空，旧工程字段缺行均为 0。九库在 production_safe 启动及异常退出恢复后复核。杭州 9 号线候选新增 2 个设计项目、3 个版本、680 个稳定点位、870 条版本点位、2 条绑定、2 条历史和 10 条设计审计。

工具保留旧表变化告警。变化涉及 schema_metadata、AP 身份 revision 及原空表新增列；完整业务库和附件仍有未验项。完整备份中九个 devices.db 单独还原并检查成功。

本机证据目录为 `test-data/NetConsole/domain-evidence-01a2524b`。逐局点结果见 reconciliation.json、crash-recovery.json、backup-restore-devices.json 和 design-increment.json。

## 2026-12-08 九局点 staging 复核

逐库检查 9 个 staging devices.db，轨交 Schema v8、698 台设备工程归属、integrity_check、foreign_key_check 及逐表逻辑指纹均通过。杭州 9 号线 2 条活动设计关联可解析。657 个 SQLite 备份文件及对应边车分别执行过隔离还原，完整应用级切换回滚仍待验收。证据为 staging-devices-reconciliation.json 与 backup-restore-sqlite.jsonl。

隔离演练完成实际目录切换及回滚。切换后的 50,006 个文件和回滚后的 45,174 个文件逐一校验通过，原 16,294 个子目录恢复。证据为 rollback-drill-switched-verify.json 和 rollback-drill-restored-verify.json。

## 2026-12-08 最新候选复核

九库主库组装检查均通过。新版 hzl10 光衰 25,461 条历史，两个端点各自独立。旧候选恢复演练和本次实际数据选择分别见 DATA_MIGRATION_FINAL_REPORT.md。
