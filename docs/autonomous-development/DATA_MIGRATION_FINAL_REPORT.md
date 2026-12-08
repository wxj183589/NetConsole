# 最终数据迁移状态

**生产切换 BLOCKED，2026-12-08。** 生产九局点仍为运行基线。备份位于 Workspace 下 `test-data/NetConsole/production-backup-01a2524b/NetConsoleData`。相邻 sha256-manifest.jsonl 包含每个文件的路径、长度及源和备份的 SHA-256。45,174 个文件，44.75 GiB，16,294 个子目录，双向清单及文件散列差异均为零。源权限记录在 permissions.acl。完整应用及权限还原尚待演练。

附件按 sites/<局点>/files 下的完整相对路径区分文件和会话目录。hzdt-09、hzl10、宁波地铁12号线分别有 103、174、70 条引用在生产和开发对应位置未解析。另有仅在开发存在的路径，未将同名跨批次日志认定为原件。证据见 attachment-classification.json 和 attachment-archive-search.json。最终可部署目录尚未生成，待可验证的历史来源及全部业务库核验。

`PRODUCTION_DATA_MODIFIED=0`
`DATABASES_REMOVED=0`
