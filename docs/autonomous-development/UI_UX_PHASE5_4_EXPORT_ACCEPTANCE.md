# Phase 5.4 原始导出

Heartbeat 按 Run、MR 和时间范围流式写入 CSV 或 JSON，保留可逆的原行 Base64。MESH 导出分别提供解析结果和从指定原始文件与行号核对的原始载荷，缺失时逐条给出 `NOT AVAILABLE`。Quick Ping 读取已结束运行登记的未压缩分段，并校验记录局点、Run 与目标。

字节还原由隔离归档夹具验证。HZL9 源码 Electron 的选定范围实测返回 `NOT AVAILABLE`，未生成文件。MESH 大文件性能、Quick Ping 压缩分段及三类正向 Windows 原生保存仍待验。
