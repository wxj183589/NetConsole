# Phase 5.6 数据完整性

本轮 60 分钟隔离测试最终计数为 Received/Raw Written/Parsed/Persisted `78,540/78,540/78,540/78,540`，Dropped `0`。停止后 parser queue、database pending、raw writer queue 均为 0。Raw spool 注册文件逐项 CRC 与摘要校验通过，SQLite integrity_check 通过。

故障恢复方面，本轮没有重复执行 Phase 5.5 已完成的强制终止矩阵。已有 Phase 5.5 强退恢复结论仍只作为历史证据，不冒充本轮当前提交验证。

Phase 5.6 所有运行使用独立 `test-data/NetConsole` 根。Production、`D:\NetConsoleData-dev` 真实业务数据、HZL9/HZL10 原始归档和真实设备配置均未修改，数据库删除数为 0。
