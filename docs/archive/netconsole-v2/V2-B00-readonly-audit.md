# V2-B00：D2 审计工具边界

本工具不是持久库的所有者，也不是产品启动流程。SQL 清单将脚本精确登记为
`READ_ONLY_DATA_GATEWAY`；存储登记只指向 Ground 索引、Online MR 数据库和
AC Mesh-Link 快照。SQLite 入口仅接受 `ground`、`online`，调用方不能传任意库路径。

输入须是已经安全筛选、静止且由本次任务独占的工作副本，目录为当前源码工作区的
`test-data/NetConsole/_runs/<task>/<run>/d2-audit-input`。只允许 TEST 模式，
不能和活动 DataRoot 重叠。不使用注册表默认根；不读取现场设备；不从原始库在线拷贝。
调用者应阻止审计期间其他进程修改或替换副本。拒绝路径穿越、符号链接、连接点、
多硬链接文件及带 WAL、SHM 或回滚日志的目标库。存在 sidecar 时停止，不删除它；
应通过经授权的独立备份流程准备一致快照。

显式使用 immutable、mode=ro、query_only、禁用可信 schema、内存临时表和
只读 SQL 授权器；退出时关闭句柄。报告仅在标准输出输出统计，不输出原始快照
元数据或原始解析错误文本。此工具的通过不等同于真实样本验收，也不是数据脱敏器；
报告中的局点、路径、索引名称和时间范围仍属诊断资料，不得自动上传。

离线调用：`NETCONSOLE_RUNTIME_MODE=test python -m scripts.dev.d2_real_data_readonly_audit --data-root <上述绝对路径> --site <局点标识>`。
