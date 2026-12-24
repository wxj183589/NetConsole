# B12 · 历史观测映射（隔离、合成测试）

这里实现的是纯数据映射，不读取文件、不验证 Bundle、不解析 JSON、不创建实际站点或设备、不写入 RawSink/影子库。调用方必须先使用已有的 8.6 明确来源契约验证完整清单、段/文件和记录；`VerifiedLegacyRow` 只是这个上游边界的类型，不是验证证明。

| 上游资料 | 观测原始对象 | 可选附件 |
| --- | --- | --- |
| Quick Ping 历史 JSONL | 原始记录行（包括原始行尾） | 不允许从历史对象重造 fping 帧 |
| Syslog TCP 历史 JSONL | 原始记录行（包括原始行尾） | 上游校验并解码的 TCP **应用层负载**。独立 SHA-256/长度，绑定在不可变元数据中；不是第二条观测，不是 TCP/IP 或网卡帧。明确缺口可无负载；缺口中的已有字节不能被宣称完整。 |
| Heartbeat 结构化历史 NDJSON | 原始记录行（包括原始行尾） | 无。来自已认证的历史结构化段，不等同于新采集 stdout/fping 帧。 |

每段使用显式登记的 issuer、旧局点 slug、collection/batch 身份、相对段名、解码后 SHA-256 和行数，绑定至已批准的 V2 UUID 局点及持久 source/session/generation。调度必须先对完整采用表执行 `validate_legacy_segment_bindings`；重复使用同一映射可重放，不同段不能复用同一命名空间，原段也不能换 pin、格式或世代后伪装新记录。使用段内从 1 开始的原始顺序作为 sequence，另保存旧 run、序号（支持 0）、旧 event ID（如有）；不使用报告时间或负载摘要代替顺序。Heartbeat 若没有逐行局点，只有通过上游已完整验证、受信固定 pin 的清单才能提供段局点，不能从文件夹名推测。

主备角色取已校验的原声明；缺失时保持 UNKNOWN，不从地址猜测。目标字段只是观测提示，没有设备身份映射。设备报告、接收和采样时间各保留原文本与声明的时间依据，无证据为 null，不生成 UTC，不使用导入时间补齐。

B01 `CaptureFormat` 未改变：所有三类入站记录的主对象都为 `HISTORICAL_JSON`。后续若需通过 Raw 仓库独立定位 TCP 附件，可单独评审并版本化附件编码，例如 `archived_syslog_tcp_application_payload`；须有仅接收已验证历史负载的写入/重放路径，不能借用现有 `CAPTURED_FRAME`。实际旧 Bundle reader、独立附件存储、真实样本及两条线路验收仍需独立接线或验证。这里的合成测试没有使用或写入现场数据。

## Linux TEST 暂存入口

`prepare_legacy_segment` 仅接收已由上游授权及验证的**解码后**单段，不直接打开
ZIP 或 gzip。传入独立来源提供的预期 V2 局点、解码后 SHA-256、字节长度及
登记过的段记录数；不得临时以待导入文件自己生成预期 pin。入口仅允许独立
TEST 运行目录中的属主专有只读普通文件，拒绝软链接、硬链接、写权限、声明超限，
并拒绝仍由合作写进程持有排它锁的输入。

入口先从同一个文件描述符读取完整文件，核对 SHA-256 与长度，再从私有匿名副本
调用绑定格式的纯验证适配器。最后对原描述符重新核对摘要、文件身份和元数据，
才把全部已暂存的记录交给后续调用方。格式失败、坏尾、计数不一致或源变更
均不提供部分可发布记录。临时文件未命名，无永久文件、不发布数据库、退出即关闭。
超过 64 MiB 解码字节、25 万记录，或 128 MiB 内部暂存空间须由上游分段，
不能无界扩大；Heartbeat 单行 64 KiB，Quick Ping/Syslog 单行 1 MiB。

每条结果保留解码流的零基字节偏移、原始行尾及原始行 SHA；TCP 附件另验 SHA 和长度。
准备回执可比对同流已提交回执：完全一致才是可跳过的准备重放，否则是冲突。
锁与同描述符校验不等价于抵御同权限恶意进程；
读取后仅使用验证好的私有暂存，不继续引用源路径。

## TEST History 影子衔接

`netconsole.tools.v2_legacy_shadow_bridge.catalog_prepared_segment` 仅接受新建并
显式启用 `Shadow(..., legacy_history=True)` 的隔离 History variant 2。默认
History 及 B09 发布路径不升级、不自动采用此 Schema。桥接重新校验完整准备回执、
归属、暂存摘要、解码段 SHA/字节长度、记录序号及连续偏移，才允许第一次写入。

History 每次事务最多 256 条，同时插入观测和定位记录。异常退出后允许同一段
以相同回执重放并补齐后续事务，已完成事务不重复新增。相同命名空间异回执拒绝。
只有在一个 History 事务内逐行对照所有记录、定位、顺序和总量通过后，才标记
该段已可查询；在这之前两个公开定位接口均不会返回段的部分记录。已完成段再次
导入重新比较，合成测试验证新增 0 条；不代表正式库迁移、B09 指针切换或真实验收。

普通定位含原行 SHA/字节长度，历史定位额外记录段名/解码摘要/行序和字节偏移，
以及可选 TCP 应用层附件的类型、独立 SHA 和字节长度。定位信息不等于归档介质：
影子 SQLite 不存原行和附件 BLOB；原行、附件字节仅可从完整准备的上下文读取。
调用方必须授权保留私下、独立校验、可重新读取的源副本，后续才能按定位复验和
重新解码附件；此桥接不建立独立 Raw 持久化或原始附件存储，也不生成解析业务事实。

## 冻结的 54 列业务对账接口

`netconsole.tools.v2_legacy_business_parity.compare_legacy_business_readback` 对账的是
8.6 冻结提交 `b8ae8de960804b4803470a5e04c9ada31eda036c` 的
`replay_observations` SQLite 读回契约，不是另定义一套精简 Ping/Syslog 字段。
已逐项核对 54 列的顺序、存储类型和可空性，定义指纹为
`dce8b43425d17ec05753f4739e2d85c117b71a71367a4fcde068a1987b36c1c2`。

- 调用方须独立提供冻结基线与候选读回的明确列名及完整有序记录。准备段的字段元数据、
  原行、可选 TCP 负载字节及全段回执均重新核验；原归档整体序号由上游明确提供，
  本工具不拿 V2 段内序号冒充旧整体顺序。
- 全列逐项比较，严格区分 NULL、空文本、空 BLOB、整数、REAL 和文本。对齐的旧声明时钟、
  旧身份提示、解析状态、消息及计算结果全部参与摘要。错误仅回报列名/安全序号，不输出业务值。
- 历史 Quick Ping、TCP Syslog 归档行和 TCP 应用层负载不互换。Heartbeat 不属于这张旧
  54 列表，不能使用此对账指纹代替其业务验收。

此对账工具不打开 SQLite 或归档、不生成业务事实。没有把目录级字节/SHA 验证当成业务
读回通过；仍须由验收调用方提供独立获得的两套结果，才能声称某个真实样本全字段一致。

### 可运行的冻结候选适配器

`netconsole.tools.v2_frozen_legacy_adapter.FrozenLegacyProfileAdapter` 仅在 Linux TEST
和显式禁止生产写入时运行，必须指定 `FROZEN_LEGACY_ADAPTER_VERSION` 和已验证的
Quick Ping 或 TCP Syslog profile。它既可传给 `prepare_legacy_segment` 作为逐行
适配器，也可在暂存完成后用 `business_reader(prepared, binding, coords, expected=...)`
重新解析已验证原行并计算全部 54 列。不读取参考数据库，不创建活动数据根或连接设备；
业务产生的设备提示仍为旧归档声明。Syslog 仅接受实际声明 TCP 的负载（保留原始大小写），
不将其当 UDP 或捕获帧。Heartbeat 不使用这个适配器。

复用的是冻结提交中的原函数体，抽到独立 TEST 模块，不导入旧 UDP pilot、服务监听器、
Bundle 库、运行时数据库代码或现场路径：

| 冻结文件 | 复用范围 | Git blob |
| --- | --- | --- |
| `collection_legacy_profile.py` | 完整历史行校验与字段提取 | `d8f09eba7131f1fe849140425ef6fdbb4d3caa70` |
| `ping_business.py` | 状态、损耗、时延规则及纯依赖 | `570a21d6b16d84f84a2050ae90805971d40cd140` |
| `protocols.py` | 仅 `parse_syslog_record` 函数 | `c5e8121b5ecba40413b0eeab70886b49bbedf651` |
| `collection_syslog_bundle_replay.py` | 仅负载解析、原始声明时间及纯依赖 | `40a18fcbb517609467ed3b4fed98c74341619f04` |
| `collection_legacy_bundle.py` | 仅 `LegacyBundleRow` 数据类 | `3b247f84c2eaa1f3ec1f528edef0d0f2f40663a6` |
| `collection_legacy_replay.py` | 两类业务投影及 `_project` 的 54 列顺序 | `9e397934ad4722a37becc198722f95dd4c54c6e9` |

合成基准由原始 8.6 代码的 `parse_legacy_line` 和 `_project` 真正写入旧 Schema 的
内存 SQLite 后独立读回，共 9 条、486 个对照单元。候选对同一合成输入重新计算；
验证的是新接线保留冻结语义，并非使用两套独立开发的解析算法。

### TEST 候选 SQLite 实际读回

新增独立的 `v2-b12-business/v2-legacy-business.sqlite`，只允许在隔离 Linux TEST
运行中显式新建。它不替代默认 V2 History、原始数据目录、B09 发布目标或正式业务库。
构建时固定解析器版本、54 列契约的指纹、历史 profile、站点及流、旧归档起始位置、
段和准备结果的摘要/长度/记录数；与任一 pin 不符时拒绝采用既有库。

数据库采用 STRICT 表保留原合同的 52 个非 BLOB 列及 SQLite 存储类型；另存外部
原行偏移/长度、可选 TCP 应用层附件类型/长度、不可变元信息摘要，原行和附件的 SHA
仍保存在旧字段中。两个原始 BLOB 不进 SQLite。`sqlite_business_reader` 先获得
实际已完成 SQLite 记录，再用本次重新验证的同源准备段严格核对定位、哈希、长度和
附件类型，仅补齐这两列，不运行候选业务解析器来替代磁盘读回。源档必须有独立、可验证
的保留副本；不具备它时不宣称可单独用候选 SQLite 重建原始记录。

写入使用每批最多 256 条的 DELETE/FULL 事务。全库与候选序列逐行对照及完整指纹
完成之前，不开放读回；已提交前缀在故障后可重放和补齐。相同内容重放新增 0 条，
同一坐标异内容不覆盖。完成指纹和已存值在公开读回前重新检查。仅有合成证据：
经历中断恢复、原输入 ABA 改回检查及独立原版 8.6 的 54 列 SQLite 对照。
不能以此替代两条线路实际数据验收、History V2 业务接线或产品发布。

## V1 Quick Ping 和 Heartbeat 的整数站点隔离采用

原件来自 V1 的两条结构化样本写入链路。Quick Ping 由
`QuickPingService` 写入 schema 2 NDJSON，每行包含 `sample` 和地址主备角色。
Heartbeat 由 `FleetPingSupervisor` 写入 schema 2 NDJSON，每行包含
`sample_id`、探测字段和 `_heartbeat_projection`。SQLite 中的状态、事件、
运行统计和 projection 不能替代原始采样。Heartbeat 的 `mr_role` 表示车载位置，
不用于推断探测地址角色。

`netconsole.repositories.v2_imported_ping_history` 提供受控采用和查询入口。调用方从
已选定的历史档案登记独立取得发行方、旧局点、运行、相对段名、解码 SHA-256、
字节长度和记录数，并显式绑定整数 V2 测试站点。Quick Ping 压缩 sidecar 可提供
解码和压缩摘要，Heartbeat Raw 索引可提供解码摘要、字节长度和行数。压缩预检
`decode_v1_ping_history_gzip` 不读取任意路径，校验完整解码证据及单独提供的压缩
摘要，受 8 MiB、10,000 行和单行 128 KiB 限额。旧段名只作来源标识。

`adopt_v1_ping_history` 先验证完整段，再在同一整数站点的 Raw 中保存精确解码原行，
在既有 History 库中以事务登记段、位置、记录摘要和历史字段。异常只留下相同的
Raw 原件时可整段重试。若进程退出后留下 DELETE journal，只有显式隔离采用允许
SQLite 自行加锁回滚。只读查询拒绝未恢复的 journal，采用也拒绝 WAL 和 SHM。
同一段重放不增加事实。不同段对同一采样的重叠会明确
拒绝整个新段。Heartbeat 使用原记录的样本身份，Quick Ping 使用运行、目标、
声明时间和探测序号检查重叠。匹配不到已知时区时保留原时间文本，UTC 为空。

`query_v1_ping_history` 在核对已批准段、原文和数据库读回一致后，按原始行序分页，
每页最多 100 行。导入为独立历史事实，没有任务、设备身份绑定、采集收据、探测、
可用性推断或实时状态写入。现阶段只允许显式 TEST 整数站点，未接入正式桌面历史
页、正式站点写入或用户文件导入入口。没有新建业务运行库，也不需要 V1 运行时。
