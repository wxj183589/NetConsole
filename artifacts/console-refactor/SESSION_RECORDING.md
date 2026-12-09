# Session Recording

## 格式与位置

每个会话写入 runtime：

```text
terminal-recordings/<session-id>/metadata.json
terminal-recordings/<session-id>/events.jsonl
```

- metadata：设备 UUID/名称、Site、协议、状态、时间、断开原因、计数、完整性和 SHA-256；不含用户名、密码或私钥。
- events：STATE、COMMAND、OUTPUT、RISK、BATCH_SEND、RECORDING_END 等；每条含毫秒时间戳。新会话不写入 `INPUT`，按键、退格、方向键、Tab 和粘贴只进入运行时编辑缓冲区；按 Enter 后才写入一条完整 `COMMAND`。历史含 `INPUT` 的录制仍由读取器兼容。

## 完整性策略

- 有界队列为 2048；实时连接线程不等待磁盘。
- 队列满时丢弃新录制事件并累计 `recording_dropped_events`，最终标记 `INCOMPLETE`，不伪报完整。
- 正常结束 flush + fsync，并计算 JSONL SHA-256，标记 `COMPLETE`。
- metadata 原子替换并有进程内写锁。
- TXT 导出流式读取完整 JSONL，不再截断在 2000 条；自动 JSONL 保留设备输出、状态和完整命令，避免把逐键原始输入复制到事件、缓存或调试文件。

## 状态

- 历史搜索、详情、分页事件、TXT/JSONL：IMPLEMENTED / TESTED。
- 输出回放：IMPLEMENTED（文本顺序查看），不是按时间节奏播放。
- HTML 导出、跨崩溃活动会话恢复：NOT_IMPLEMENTED。

## 双日志

- 自动操作日志在会话创建时启动，按会话保存 metadata/JSONL。
- 手动会话日志由用户单独启动、暂停、恢复和停止，可导出 TXT/JSONL，并记住最近保存目录。
- 手动日志在 writer 内使用同一套行编辑器投影 `COMMAND`：只写入已提交的完整命令，支持 BS (`0x08`)、DEL (`0x7f`)、连续退格和粘贴后编辑；设备回显中的退格控制码不落盘，但真实 `---- More ----` 设备提示保留。
- 两套 writer、状态和丢弃计数独立；SFTP 传输不阻塞终端日志线程。

## 2026-12-09 控制台与无线采集收尾

- 控制台根因：输入在传输线程成功写入后曾立即持久化为 `INPUT`，没有经过与设备行编辑一致的内存缓冲；现由 `InputEditor` 在 SSH/Telnet/串口写入成功后统一还原提交命令，连接重连时清空未提交缓冲。
- 设备回显根因：日志投影层曾把 pager 文本作为噪声删除；现保留 `---- More ----`，自动翻页的空格/回车只作为交互控制，不形成 `COMMAND`。
- 无线采集先持久化 AP 主资源，再尝试 AC 概览和可选能力。能力未登记记录 `UNSUPPORTED` 并继续，设备命令失败记录 `FAILED` 并继续；结果明确为 `SUCCESS`、`PARTIAL` 或 `FAILED`，缺失字段不写入伪造零值。
