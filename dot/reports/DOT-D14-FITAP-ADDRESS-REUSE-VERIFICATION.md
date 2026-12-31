# DOT-D14-FITAP-ADDRESS-REUSE-VERIFICATION

核验日期：2026-12-31（UTC+08:00）。只读取既有 VLAB 中 SHA 核证的隔离资产；不扫描 E:\1，不修改原始数据、V2 代码，不进行迁移。

## 结论
| 来源 | 同设备改址记录 | 同MAC/SN | 历史跨MAC IP组 | 跨MAC/SN/UUID组 | 日期明确的多MAC组 | 同AC/APID多身份槽 |
| --- | --- | --- | --- | --- | --- | --- |
| E09-archive | 97 | 97 | 95 | 95 | 0 | 0 |
| E10-archive | 639 | 639 | 621 | 621 | 0 | 0 |
716 个历史地址组的记录明确呈现 **不同 MAC、序列号、AP UUID 使用过相同地址**。这不是 716 次 DHCP 租约或 716 次换机，且不能据此认定同时冲突。95/621 组全部依赖未注明有效时期的 previous_state；在带 changed_at 的 current state 中多 MAC 组为 0。进一步加入 archive 的 ac_fit_ap_resources.collected_at：杭9 675、杭10 949 个有时间、MAC、序列号的不同地址，仍无带日期两种 MAC 组。目录快照无既有隔离副本，未访问原始路径，记 UNKNOWN。
736 组改址同 MAC/SN 且明确同 AC，配对状态中没有 DHCP 租约/事务字段；地址变化已核证，分配方式（DHCP/静态）和租约有效期 UNKNOWN。历史 AP UUID 多 MAC、多序列号组均 0；同 AC/APID 不同 MAC/SN/UUID 槽 0，无退役/换机实际记录，禁止将地址复用冒充设备替换。
## 最小证据示例
| 来源 | 地址组引用 SHA | 身份 A 记录/状态 | 身份 B 记录/状态 | A 时间/B 时间 |
| --- | --- | --- | --- | --- |
| E09-archive | c31e5f0df3b622fbb6576107220ca76c12c647ca0512d771c9585f145c506c34 | 51ecbce52307695fa67e9e5e5b7f6c6fd55ec7b4839ec4df05836662043399de / 07fec17241166cce6db0f6fb3e55d7e70c9f404b3f19b64beffad41d8d5048ab | 15bc682296ccabe15a5e8c1d2bf51605dc9a1b54ff2e698023c54bdefee8cc92 / 5f320a5e5d3cc5d0da810699bfc5a51a42936a170856a0ea67e6e441dd98467b | UNKNOWN / 2026-12-17T16:50:24 |
| E09-archive | aea8e083aaa5bf764463a5517969933965ad56a8247c570713909ec530fa381d | 51ecbce52307695fa67e9e5e5b7f6c6fd55ec7b4839ec4df05836662043399de / 7a8998a140a0c6fbd6c01a1302fc42239fc68534d041f1a8452dee888cc729a5 | fbbbc6121e29ed1da4e4765679876f0daa77f5bbb5fcc5622784072a0666eafd / 02281297a1d96785033dc8afbb1b101337efe53b2381a0d5414655a9b9872678 | 2026-12-17T16:50:24 / UNKNOWN |
| E10-archive | 640fd60b31df2c3dfb6eb3f12eac270d3da64df7f7242e39aa566f9cd39109e9 | b24d8a3add49d6b17efe9652db1089f110129b1fdc111d7e6f36ef9b4f2051bd / 223e9ef9dc4247989d3a15480cd6a6efefabedabf8cce5fabc0c6b4dc9a85b42 | c9b14770e08e85e4aa76b030029ea8ac3e44a2cfbe79382a96964279e1785115 / c1238c55c2311e8e6d4c4b8cc41285ef6825aa413ef98d163d957128f82504c3 | 2026-12-17T17:18:14 / UNKNOWN |
| E10-archive | 6bc1e3fffb0094e987511a2804246f271b0e55ad1fe6bd5e8a2a1b69b00e2b66 | bf476b32f05c5d04e1a273882ec6e72417e1a5783458ffc2181db08c3148063c / 1b17434f7246e15f9a1937e4321fac4d61b5a8d0093a1d57c79aa192bfc4bd2f | c5c562640e5453e5d23f40e6afa9268406a829faf80a24ae204dfd9572e9ac4c / a1386053559f78c48bc3bdc1d2c5ca07b331e16f779e91af8b461390acd0ce86 | 2026-12-17T17:18:14 / UNKNOWN |
完整 12 条脱敏引用及数据库 SHA 在 D14-EVIDENCE.json。Expected：已核证同设备改址保持整数 ID；同 IP 不得合并不同 MAC/SN 身份；无真实退役与位置证据不转移旧设备历史；本轮未证明连续占用、同时冲突、租约和换机；不新增关系 G1/G2。
