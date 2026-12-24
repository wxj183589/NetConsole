# 存储审计与迁移脚本

本目录保存 SQLite 存储盘点和生命周期分析工具。脚本必须明确数据根、读写模式和回滚边界；不得把 Legacy external HistoryStore 作为迁移或维护对象。

`audit_engineering_state.py` 是只读盘点工具，不得访问或修改 `D:\NetConsoleData`。

## V1 交换机观测回放

`query_v1_switch_observations.py` 复用设备 Static 转换的精确 UUID 对账结果，按目标交换机整数 ID 分页查询 V1 LLDP 或交换机光衰。依赖主线 `convert_v1_device_static.py` 与 `quiescent_sqlite`，只接受获准的真实开发库或隔离运行目录。

- 命令行需显式指定源局点、目标局点、目标 Static 快照、已核准的源 SHA-256、设备整数 ID 和查询流。目标快照只能来自 Workspace 隔离运行目录。
- 四种查询流为 `lldp-current`、`lldp-history`、`optical-current`、`optical-history`，每页最多 40 条，使用 `--after-id` 接续。源文件摘要变化须重新对账。
- 仅返回设备 UUID 和行内局点都准确匹配的记录，局点缺失或冲突计入 `scope_unconfirmed_rows`。不按名称、管理 IP、MAC 或接口名称关联设备，也不推断 AP 设计归属。
- `legacy_snapshot` 与 `legacy_retained_change` 分开返回。`missing` 保留原意，不能解释为 AP 离线。时间保持源文本，不猜时区或重建事件。
- `raw_reference_present` 仅说明源行有 Raw 引用，不证明文件存在或原文有效。查询不打开该引用，不暴露原始路径、UUID、凭据或整行 JSON。
- 该入口只提供离线只读查询，尚未接入产品 GUI，不写入 V2 Current、History 或 Events，不授予采集成功或正式事件导入权限。
