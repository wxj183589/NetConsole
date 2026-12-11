# 杭州两线历史会话逐项核对

2026-12-09，历史来源核对 PASS，车载 MR 会话恢复 PARTIAL。

| 局点 | 正式库索引 | AC 原始回显及元数据齐全 | 仅结构化观测 | 新建车载会话 |
| --- | ---: | ---: | ---: | ---: |
| hzdt-09 | 74 | 74 | 0 | 0 |
| hzl10 | 4,395 | 4,393 | 2 | 0 |

逐项清单在 Workspace 的 `test-data/NetConsole/v124-hangzhou-final/phase2-mr-audit.csv`，SHA-256 为 `22a06be4f2e31b2f0b6974ba57cbf68f28b30f4e076292959fede3b49ea1fcb4`。COMPLETE 指 AC 轮询证据齐全。每行保留来源库、局点、源端控制器行号与 UUID、起止时间、结构化计数、原始引用、哈希及结论。没有发现需要重建的车载采集元数据。

使用 session_id 关联 AC 快照元数据，按来源库 devices.id 解析控制器 UUID，核验元数据局点及 raw_reference。对原始回显和元数据同时校验完整备份 SHA-256 清单与正式根文件。两库所有链路的 snapshot_id 与 session_id 联合关联无悬空。独立连接 integrity_check 均为 ok，foreign_key_check 均返回零行。杭 10 多出的两条来自内网开发来源，保存四个快照、78 条观测，其中一个会话的 train_id 均为空。保留已知结构化详情，原始段待补。

查遍完整备份清单及 65 个 ZIP 的成员名，两线目录和所属 ZIP 均未发现独立车载会话元数据。其他局点的元数据归属原站。地面事件和 AC 观测属于各自的采集来源。已有 AC 原始数据均已就位，本轮业务恢复写入为零。
