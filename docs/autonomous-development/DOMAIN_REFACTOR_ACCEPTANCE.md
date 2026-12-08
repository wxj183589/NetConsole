# 三域重构阶段验收

**PARTIAL，2026-12-08。** 产品实现 d155f504。AP 工程单写与表格导入均通过轨交 API，单写任务在提交事务时复核 AC 与 AP 归属。编辑器检查轨交及原元数据写权限。设备工程字段及全域回传审计仍需补齐。

候选杭州 9 号线在真实 Electron 中读取到 117 台设备。1920×1080、2560×1440 各打开设备档案、无线管理、组织结构、AP 布点设计。8 张截图及页面记录见 domain-evidence-01a2524b/electron.json。车站、区间、工程批量编辑、设计绑定与恢复、两侧光衰详情、多局点切换和应用重启的业务闭环尚未完成。

备份、恢复、冲突和生产门禁分别见 DATABASE_REBUILD_ACCEPTANCE.md、DATABASE_RECONCILIATION.md 和 DATA_MIGRATION_FINAL_REPORT.md。

## 2026-12-08 九局点 staging 复核

九局点隔离 v8 重建及备份 SQLite 还原通过。双尺寸实际 AP 详情、两侧光衰、区间、设计版本及局点切换已取得截图。安装态旧工程写入与轨交读取不一致，完整应用回滚及生产目标根验收仍待完成。

候选 Electron 已实际将 28.XSL-S-01 关联到 YAP26-01，应用重启后再次打开仍显示该绑定，解除后历史包含建立和解除两条记录与原因。重启前后为两个不同源码工作树状态。截图 actual-ap-associated-after-restart.png 和 actual-ap-association-history.png 保存在任务证据目录。批量关联、版本迁移预览和版本恢复仍待真实 UI 验收。

## 2026-12-08 最新候选复核

PARTIAL。真实 Electron 在内网候选验证双尺寸、独立双侧光衰、重启读回和 9 条生产增量筛选。生产切换和现场长时间采集待验。
