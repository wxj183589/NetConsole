# C14：原生 V2 已封段 Raw 交接文件（隔离 TEST）

`netconsole-v2-sealed-raw/v1` 是单代次的 **V2 原始证据交接文件**。它不是 8.6 Collection Bundle：旧 profile 不支持该行格式、来源身份或封段证据，见《C14：V2 Raw 封段与冻结 8.6 Bundle 的兼容性》。它也不是导入器、生产发布、网络传输或应用默认导出入口。

- 受信任的隔离装配已完成 C14 封段后，调用 `netconsole.storage.v2_sealed_transfer.export_sealed_transfer(sink, destination)`。目标必须是同一 canonical POSIX TEST 运行下、已存在的 `0700` 私有 `v2-transfer` 目录里的 ZIP，目录和源 `v2-capture` 同级并独立于活动 DataRoot。禁止生产写入。数据从已经确认的范围读取，不从旧解析结果填充；调用前仍须核对数据授权和敏感性。
- 双成员固定顺序：`observations.bin` 包含逐条大端 32 位「规范回执长度、原字节长度」，随后是原回执及原字节。按 Sequence 数字升序。文件可为空（仅显式空封段）。`manifest.json` 规范 JSON 包含明确的 profile、封段身份/摘要、可选源描述精确字节的 Base64 表示及观测文件长度/SHA-256。保留现有 V2 类型和原始字节，不能把进程诊断当 ICMP、把 CLI 文本当 SSH 传输字节，或把缺口推成现场事实。
- 读写沿用封段的 4,096 条、64 MiB Raw 硬上限，按记录保留有界内存。保存源封段后还在同一流锁内重读已确认记录。暂存文件 fsync 后同一描述符上验证 ZIP 结构和记录，防 ZIP64、额外成员、链接式成员、压缩或尾部附加载荷等格式歧义；经不覆盖的硬链接发布，移除暂存名后 fsync 目录。若目录确认失败，抛出 `TransferPublicationUncertain`，不报告发布成功；若进程在链接之后、移除暂存名之前被强制终止，验证器拒绝双链接、不会当成完成文件，须隔离留存检查。
- 独立核验用 `verify_sealed_transfer(path, expected=SealedTransferPin(...))`。预期 pin 通过可信渠道获得（指定的 StreamKey、排序回执 SHA-256、整档 SHA-256）。不能从接收来的 ZIP 自己生成预期 pin。核验同一句柄上的完整档案、原始观测及回执，并复算封段摘要，不解压释放文件，也不导入或投影。摘要不提供人员/设备身份签名。
- 本模块有独立合成验证；现有 Ground C03 可由可信的隔离启动装配指定内部目标：完整 Raw 封段后才允许导出；停止、硬盘压力、部分任务或不可确认发布不会标为已导出。其界面只返回状态，不回传物理路径，默认产品不调用。尚未进行 Windows 互操作、发送方传输、接收设备独立验收或生产落地。

独立接收目录的权限、运行归属和产品交接回归见 [F02：原生 V2 封段档案的独立接收核验](../../archive/netconsole-v2/F02-native-transfer-handoff.md)。

已封段导出复用同一源文件验证结果、不减少独立整档复核的测量及故障边界，见 [E07 导出存储成本](E07-sealed-export-cost.md)。
