# F03：接收端单条原生 Syslog 离线验收

这是 Linux/POSIX TEST 下的一条产品链路，不是正式跨机导入器、自动网络传输或 Windows 验收。发布默认行为不变。

- 发送端：已有 C06 端口生成应用层字节、序号、类型和接收时间，FileReceiptSink 封段，按 `netconsole-v2-sealed-raw/v1` 导出。它不是 8.6 Collection Bundle，也不是线路原始网络帧。
- 接收端：可信启动代码调用 `GroundV2Wiring.for_received_syslog(staged=..., site_alias=..., archive_pin=..., origin=..., shadow=...)`，把返回的只允许离线重放和历史查询的能力交给 `create_app(..., ground_v2_wiring=...)`。接收 run 私有传入目录、独立 Raw 和预建的隔离 Shadow 同属一个 TEST run；不开放 HTTP 上传、路径或信任参数。
- 必须从可信交接分别取得整包 SHA-256、stream、顺序回执摘要，以及 C06 来源、序号、payload 长度/SHA、主机接收时间。包内不含已认证的站点别名、对端接收时间等上下文，不从文件推测这些值。无可信交接不得登记。
- 只接受无额外 source descriptor、恰好一条、最大 65,535 字节的原生 C06 观测。校验同一打开文件描述符、整包、所有记录及来源后，才将不可变原字节和规范回执落在接收端并重建相同 seal。多条、超限或相冲突证据不覆盖。兼容中断后已存在的相同文件或已封段的相同副本；无法解释的临时文件拒绝自动修复。
- 产品现有 OFFLINE_REPLAY 负责有版本的解析和 Catalog/History 写入；已有 History GET 可读取结果。重复采用/重放不新增事实，不开启任何现场采集。普通 GET 不读取传输包。
- 合成来源：独立发送和接收 TEST run，原始终止字节、接收时间、摘要、规范回执和 seal 一致。以实际 Backend HTTP 启动和查询验证，非桌面/现场证据。不验证生产授权签名、多机网络、整站导入、断电持久性或 Windows。
