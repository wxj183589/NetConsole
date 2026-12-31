# DOT D13 / F200 — 最终正式修复版本 9,693 条真实报文全量回归

- 状态：**PASS（Parser 与历史投影兼容）**；Product 实际四库持久化及回读 **NOT VERIFIED / WAIT ROG**。
- 正式源码与生产修复提交：`4e326890e7ac56a7f28178f9f6d227afa01e189b`，此前 GitHub nc-v2 已回读一致。Dot 独立候选 `e8378e66566abdcaca2de1d9ecd2c4fd8a14e774` 与此生产修复整树一致，无须重复合入。
- 修复前基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`；两次从精确 Git commit archive 在 VLAB 中提取隔离代码，对三个相关源码文件与 Git blob 校验（CRLF/LF 正规化，原始 blob SHA 见 JSON）。
- 使用 D08 既有隔离真实数据：两线索引以 SQLite mode=ro&immutable=1、query_only=ON 打开，按照索引的 Raw file ID/行号、归档 manifest 和逻辑 NDJSON SHA-256 复取真实报文，严格 Base64 解码。每轮逐条比较唯一哈希记录引用、Raw payload、NDJSON 行、逻辑成员及 V1 时间字段的证据摘要。没有重扫 E:\\1、没有改原始资产、旧数据库、正式数据库、生产代码或主线。

## 1. 全量结果

| 指标 | 杭9 | 杭10 | 合计 |
|---|---:|---:|---:|
| 索引预期/实际处理/通用解析成功 | 8,684 | 1,009 | 9,693 |
| 正确提取 hostname | 8,684 | 1,009 | 9,693 |
| 正确保留显式年份至 reported_time_text | 8,684 | 1,009 | 9,693 |
| 解析失败、异常 | 0 | 0 | 0 |
| WMESH PARSED | 8,480 | 1,001 | 9,481 |
| WMESH PARTIAL | 204 | 8 | 212 |
| WMESH 专用全部字段与修复前一致 | 8,684 | 1,009 | 9,693 |
| WMESH 事件类型与 V1 已核证索引一致 | 8,684 | 1,009 | 9,693 |
| payload/行/逻辑成员/时间证据逐条未变 | 8,684 | 1,009 | 9,693 |

212 条 PARTIAL 是原业务字段不完整状态，非新增 parser 失败；未填造缺失字段。Peer MAC 可比 9,391/9,391 一致，previous peer MAC 可比 2,842/2,842 一致；缺失字段未强行推断。附加 G0 14/14 脱敏 SHA、核证字段、Header 通过，但绝不代替全量。

## 2. 修复前后字段

| 字段 | 修复前 | 修复后 |
|---|---:|---:|
| hostname 匹配真实 Header | 0 | 9,693 |
| hostname 错误等于年份 | 9,693 | 0 |
| reported_time_text 保留显式年 | 0 | 9,693 |
| reported_app_name 错含 hostname | 9,693 | 0 |
| message、priority、format、facility、severity、terminal bytes 排除长度 | 基准 | 9,693/9,693 不变 |
| 无显式 offset 时 aware device instant / source_time / source_timezone | 9,693 缺失 | 9,693 缺失 |
| V1 device_time / receive_time / event_time / source / data_quality | 既有只读证据 | 9,693/9,693 摘要一致 |

原始 Header 表达设备时间文本，不等于接收时间。年份修复不会推断设备时区、UTC offset 或事件排序；V1 的接收/事件/设备时间证据未改写。

## 3. 历史 Facts 验证

将修复前真实报文解析字段全部哈希，与修复后 `_payload_fields(...,_pre_h3c_year=True)` 对账 9,693/9,693 完全一致；`_verified_parser_projection(...,pre_year=True)` 同样 9,693/9,693 一致。使用每条真实 Raw 重构两种旧持久化行布局（21、22 列，合成隔离 ID 不代表真实设备），分别由生产 `matches_verified_syslog_fact`、`historical_syslog_fact` 核证并保留旧行：每种 9,693/9,693 通过，共 19,386 次。每种布局无 Raw、错误 Raw digest、篡改映射的三个负向条件各 9,693/9,693 拒绝，共 58,158 次。不是读取既有 V2 生产 Facts 行，未对生产四库进行写入、冷读或验收；ROG 负责后续 Product 对账。

## 4. Raw SHA-256

每个 payload 的 SHA-256 见 `../datasets/d13-final-replay/D13-RAW-SHA256.tsv`（9,693 行唯一哈希记录引用，无报文内容/设备名/IP/MAC）；源归档 SHA、索引 SHA、28 个逻辑 NDJSON 成员与实际容器 SHA 均见 JSON。两次输入来源和排序完全一致，逐 Raw bytes 比较 SHA 前后不变，9 个被引用的隔离文件前后哈希一致。

- 杭9 按 file_id/id 顺序，对每个 payload 的 8 字节 big-endian 长度前缀及原始字节串联计算 SHA-256：`2164d6f35f7da591375fad6c0e671f98eeb05053a92682a3cfbca3f045157241`
- 杭10 同算法：`570f3ca40ea8cd8c38005442b4d8b4b67e88fca5a212b2bef1348f9497eed85d`
- 两线 payload SHA 列表规范 JSON 摘要（保留上述顺序）：`2b92daa6c3d483f5a7f547581e8ca1385d40f68b3fbe2f2b0d3ad832dba49625`

以上皆是隔离副本既有真实输入；源压缩包 SHA 引用此前已核验台账，不声称本轮重读原压缩包。回归脚本和两个独立运行 JSON 留在本机 VLAB，未上传任何原始数据库、完整日志或报文。G2=0，**Product Raw/Facts/History 持久化与重启冷读由 ROG 在独立场景核验**。
