# B12 · 历史观测映射（隔离、合成测试）

这里实现的是纯数据映射，不读取文件、不验证 Bundle、不解析 JSON、不创建实际站点或设备、不写入 RawSink/影子库。调用方必须先使用已有的 8.6 明确来源契约验证完整清单、段/文件和记录；`VerifiedLegacyRow` 只是这个上游边界的类型，不是验证证明。

| 上游资料 | 观测原始对象 | 可选附件 |
| --- | --- | --- |
| Quick Ping 历史 JSONL | 原始记录行（包括原始行尾） | 不允许从历史对象重造 fping 帧 |
| Syslog TCP 历史 JSONL | 原始记录行（包括原始行尾） | 上游校验并解码的 TCP **应用层负载**。独立 SHA-256/长度，绑定在不可变元数据中；不是第二条观测，不是 TCP/IP 或网卡帧。明确缺口可无负载；缺口中的已有字节不能被宣称完整。 |
| Heartbeat 结构化历史 NDJSON | 原始记录行（包括原始行尾） | 无。来自已认证的历史结构化段，不等同于新采集 stdout/fping 帧。 |

每段使用显式登记的 issuer、旧局点 slug、collection/batch 身份、相对段名、解码后 SHA-256 和行数，绑定至已批准的 V2 UUID 局点及持久 source/session/generation。调度必须先对完整采用表执行 `validate_legacy_segment_bindings`；重复使用同一映射可重放，不同段不能复用同一命名空间，原段也不能换 pin、格式或世代后伪装新记录。使用段内从 1 开始的原始顺序作为 sequence，另保存旧 run、序号（支持 0）、旧 event ID（如有）；不使用报告时间或负载摘要代替顺序。Heartbeat 若没有逐行局点，只有通过上游已完整验证、受信固定 pin 的清单才能提供段局点，不能从文件夹名推测。

主备角色取已校验的原声明；缺失时保持 UNKNOWN，不从地址猜测。目标字段只是观测提示，没有设备身份映射。设备报告、接收和采样时间各保留原文本与声明的时间依据，无证据为 null，不生成 UTC，不使用导入时间补齐。

B01 `CaptureFormat` 未改变：所有三类入站记录的主对象都为 `HISTORICAL_JSON`。后续若需通过 Raw 仓库独立定位 TCP 附件，可单独评审并版本化附件编码，例如 `archived_syslog_tcp_application_payload`；须有仅接收已验证历史负载的写入/重放路径，不能借用现有 `CAPTURED_FRAME`。尚未接通实际旧 Bundle reader、附件存储、影子 SQL、真实样本或两条线路验收。本提交没有使用或写入现场数据。
