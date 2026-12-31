# DOT-D08-MR-MESH-TIME-SEMANTICS-VERIFICATION

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 1. 时间语义及 4 条差异
| 现场包 | 总数 | COMPLETE / DEVICE_TIME | CLOCK_OFFSET / RECEIVE_TIME | CLOCK_JUMP / RECEIVE_TIME |
| --- | --- | --- | --- | --- |
| E09-archive | 8684 | 8159 | 522 | 3 |
| E10-archive | 1009 | 4 | 989 | 16 |
杭10 的 1,009−1,005=4，全部有设备时间且质量 COMPLETE。不是缺失记录。第二轮杭10偏差 P50 +41.395 秒、范围 −783.690 至 +42.115 秒（device−receive），不能直接解释成传输延迟。以下是四条实际记录，均为设备时间早于接收时间：
| 记录 SHA 引用 | 原始行号 | device−receive 秒 | 质量 | 事件类型 |
| --- | --- | --- | --- | --- |
| 201acb071bd2e4f804945db48c33fa862197a1892aa63fb8018fbea6bf4a153e | 513 | -1.722 | COMPLETE | MESH_LINKDOWN |
| aede533d5ca217199f530027aa5d45f02a2329ea8a77a37a39c92fef45984007 | 109 | -3.704 | COMPLETE | IFNET_PHY_UPDOWN |
| 8bdc2bd36288d8cc2caf798ece21966e2630b49765a92fd890b1b0280dcb76e7 | 111 | -3.705 | COMPLETE | MESH_LINKUP |
| cabcfd2b37e83b49aac8d4f4a0b4bcb92585edd12b380df2d99c36531f214b7b | 112 | -3.705 | COMPLETE | MESH_ACTIVELINK_SWITCH |

V1 源码参考 main@3c4c23fd2681a2058f00d69318fce51364ea2234，src/netconsole/services/ground_unattended/syslog_runtime.py:2593–2616,2787–2813：绝对偏差≥5秒标 CLOCK_OFFSET，较上一差值变化≥60秒可标 CLOCK_JUMP；仅非上述两类且有设备时间才采用 DEVICE_TIME。本轮对存储质量→业务事件时间选择逐条复核 9,693/9,693 一致。这里没有独立证明每台设备的实际 NTP 状态、网络传播延时或真实时钟偏差，不能将这三个概念混用。不同文件及会话内时间可连续对照，但相同设备时间可能因不同接收序号而对应不同事件；不得仅以时间去重。

## 2. H3C 报头真实格式及已确认 Parser 缺陷
更正 D05 对年份的推断：9,693/9,693 条报头时间后有显式四位年份，格式为 月 日 时:分:秒 年 主机；均未携带显式 UTC offset。旧 raw.hostname 与报头主机一致 9,693/9,693。保留 receiver-derived V1 时区为历史事实，并不意味着报文本身携带时区。
V2 src/netconsole/services/local_network_services/protocols.py:237–270 的通用 rfc3164 parser，经 syslog_facts_parser._payload_fields 实测：9,693/9,693 将年份误认作 hostname，reported_time_text 丢年份，reported_app_name 包含真实主机 token。此为 **CONFIRMED_DEFECT（纯 parser 元数据）**，尚未证明正式 GUI 身份或四库失败。WMESH 专用事件类型仍全部匹配，不应误判为整个 Parser 不兼容。
| 来源 | 记录引用 | 原始 payload SHA-256 | 父 NDJSON SHA-256 | 行 |
| --- | --- | --- | --- | --- |
| E09-archive | f020b5607f804bc9575909d8e148e623d6eff6a4cc3a6b0c8c840f0acb9b5c84 | 5e7fea3ae7fff0e5ccdf67c55d30ad59b57c13bb50293da2bbbde145e556a8dc | 7dfcb1b88fb7e30001a953b39de3167792f2c66c43d8ec35cd19a1df6090ed40 | 2 |
| E09-archive | 378e797ea765fb1776aaeb21f9645a2b6ffa84dd94c885db0a47191e065dfba3 | 0aeb009eb51267b8ff84860e9b202e9170e211c79df6db68c5b72b71262c28e9 | 7dfcb1b88fb7e30001a953b39de3167792f2c66c43d8ec35cd19a1df6090ed40 | 3 |
| E09-archive | d400acc1ce7cee1ec8bd43c2cdeeaa56bd712970486789ede40d4c10bf2ebf4c | 22474a1fb7fa580b61344d17834eb4009f53d8014014c10b717e626774e972dd | 7dfcb1b88fb7e30001a953b39de3167792f2c66c43d8ec35cd19a1df6090ed40 | 4 |
| E09-archive | bd593916d70ebaec8d91679edc8a0d65a3dc182afb0ac51ba58c647a5c1427af | 8ad2f86b0257392d3ba992f3d4687ffe3ede4f2eda8b39edd7ecd4bdbc0d5617 | 7dfcb1b88fb7e30001a953b39de3167792f2c66c43d8ec35cd19a1df6090ed40 | 5 |
| E10-archive | e3f437945efc4cf333d9d217f3a4e35c87629a82e2d6ccf54de5fa9f1c4dcd9a | 4c34fcc93b5794d42309ab2afd7f9ad01f9c1ba9513bb6a51b61c5099dc373de | c69c3dc2b630e23e92b657c321ee5aa2702ac0e9c57c60b50a04e1a99c71cf24 | 28 |
| E10-archive | 39af51294c4e802f2e60c4605fe0cca2c8cb07d0f16b3bb3db99ca009d1ba7c7 | af3fafa02e2ce91e21e54e1ada250822cc0a660b7d0571b062360b71936d701f | c69c3dc2b630e23e92b657c321ee5aa2702ac0e9c57c60b50a04e1a99c71cf24 | 29 |
| E10-archive | 82493ef0113b7d1ab34692222a2bccea7cda7eb8451112ef17f547461c3f45ff | 24de48d48a492fb3bbd8c4c5365b2ce01c9f616a0c5f6c57123f5e51322ae1a6 | c69c3dc2b630e23e92b657c321ee5aa2702ac0e9c57c60b50a04e1a99c71cf24 | 30 |
| E10-archive | 6e23d3d8531c90b0e6eed83893d38409d18866a088d67930e250e78d77a69ba4 | 236dcd288be7a787f4463faac81a2a3ec8261c1177ca8b7ce3d4613d65f1e7bf | c69c3dc2b630e23e92b657c321ee5aa2702ac0e9c57c60b50a04e1a99c71cf24 | 31 |
安全复现：manifest 中 G0-WMESH-09-device-01.syslog，用 _payload_fields 断言 reported_hostname 为 DOT-HOST 且 reported_time_text 保留 2026，真实缺陷修复前失败。无明确 offset 不构造 aware device instant。V2 v2_persistent_syslog_history.py:78–110 持久化接收时间、reported_time_text、device_time_with_offset；v2_persistent_syslog_facts.py:279–280,437 以接收时间及会话、流和序号建立稳定顺序。
应区分 reported_time_text / device_time_with_offset / received_ns / business event_time 选择；保留 V1 质量与 event_time_source 的证据语义；V2 回放是否沿用 V1 选择规则由 ROG 确认，当前只证实接收排序与纯 Parser，不能把 V1 历史结果直接灌入 V2。
