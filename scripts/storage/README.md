# 存储审计与迁移脚本

本目录保存 SQLite 存储盘点和生命周期分析工具。脚本必须明确数据根、读写模式和回滚边界；不得把 Legacy external HistoryStore 作为迁移或维护对象。

`audit_engineering_state.py` 是只读盘点工具，不得访问或修改 `D:\NetConsoleData`。

## 探测历史的只读采用预检

一次性转换可调用 `scripts.storage.verify_v1_ping_history.verify_segment`。传入独立审核的原段类型、旧局点、旧运行 ID、解码后 SHA-256、总字节数和记录数，并传入 `reconcile_device_identities` 的内存结果和同一份 V2 Static 导出。工具验证整个原段，逐条保留原字节、偏移、序号和时间。只有原时钟带明确偏移时才生成 UTC。同设备 UUID、原 IP 和原主备声明全部精确匹配时才返回设备和地址 ID。无法绑定的记录只保留原文和原因。汇总不输出设备 UUID 或地址。

输出供后续显式历史回放核验。现有 Quick Ping 正式事实要求真实 Task、Session、完成证明及序号 0～2，不接收旧长批次。不得拆分旧批次以伪造任务。Heartbeat 车端位置字段不代表管理地址角色。此工具无数据库读取或写入、无网络采集，不注册来源，也不发布历史接口。
