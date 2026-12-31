# DOT-D11-GOLDEN-DATASET-CANDIDATES

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 样本发布边界
G0=14（脱敏原协议报文，实际源 payload/NDJSON/容器/数据库 SHA 与行号）；G1=6（已核证同物理设备改址的前后状态投影）；G2=0。所有样本仅限脱敏局部语义，原始数据未上传。原报文不含 offset，年份保留。MAC 和 host/端点名称替换为测试别名；不保留真实厂商 MAC 派生、设备定位或跨场景身份，不得用它验证 BSSID 算术。G1 只确认状态对账，未产生正式 V2 ID。原始源引用保留在 manifest 中，不导入旧历史。
| 样本 | 评级 | 脱敏副本 SHA-256 | 源记录引用 |
| --- | --- | --- | --- |
| G0-WMESH-09-device-01 | G0 | 06b71e9737db32f9de4e06190e208660bff4d272fa3c5ca9e9145f6d82402102 | f020b5607f804bc9575909d8e148e623d6eff6a4cc3a6b0c8c840f0acb9b5c84 |
| G0-WMESH-09-device-02 | G0 | 443436e192e37e3b08e93f331877da4f33e444b1e15592b5e1a392ac3b54a485 | 378e797ea765fb1776aaeb21f9645a2b6ffa84dd94c885db0a47191e065dfba3 |
| G0-WMESH-09-negative_gt30-03 | G0 | b1f74b35255a2a13890b7a64e042a0b3dfa231b7156fb52ca1a72f248ea1e28b | 6487fd4375e16f46238a0b0a7e190fd168ca8c64086a8cb1938d70a2b4a53fed |
| G0-WMESH-09-negative_gt30-04 | G0 | 500e0184e198098a2345d704a1711e47b3985053b880bf12484b0ec9c27b6bf5 | 49fe732138a7d7db71a8b5013d848f297bbeec80b8014eb949a3b56ff6db548f |
| G0-WMESH-09-receive_near-05 | G0 | 12d03df19f69c33af64c265b7971190b36e1132f2f3fb19657fb72c7677a02e6 | 60481b7cd50a3d597352acdd22e988b7a8e6ae5dfdace6db2180f3355a20fc26 |
| G0-WMESH-09-receive_near-06 | G0 | c3ae5ccfd30a416ea77c9a2397d8d127399d1d07280d2af87f129747ac083329 | b96118106d8e2f2303dd18c350e04d6db5025235f78931eebe0f1f30678822b6 |
| G1-FITAP-09-ADDR-01 | G1 | 1384a2002355b0ffc9d3f0ffc86064495cb39c555ee32ca74153312e1d4b81a6 | 51ecbce52307695fa67e9e5e5b7f6c6fd55ec7b4839ec4df05836662043399de |
| G1-FITAP-09-ADDR-02 | G1 | b6694ec9c8bdbd71f13453bc43102130677f36317ff12d4dc0e86fc6a2da8732 | 82fd7573898f6c9ac06f22bc62b7ebb702ed62b10e8049f7268dbb419bedfc13 |
| G1-FITAP-09-ADDR-03 | G1 | 46ca172ceedbe2a3d02102ef38fe73c518c51e7d873dffe53b54e444086a5def | c2b6015ca9ad5f83837216c6048589f25ef97a7d711a2d7dfa214f2722874aa1 |
| G0-WMESH-10-positive_gt30-10 | G0 | 06e471b654abcb5feb49dfcaa0943b4200c9f4181aace1dc04d6c0866d5ebb48 | e3f437945efc4cf333d9d217f3a4e35c87629a82e2d6ccf54de5fa9f1c4dcd9a |
| G0-WMESH-10-positive_gt30-11 | G0 | cd1ebec4a2ce507d8a65e7a6ee5d42e34acf3e426bb5675317a907f33059f0e9 | 39af51294c4e802f2e60c4605fe0cca2c8cb07d0f16b3bb3db99ca009d1ba7c7 |
| G0-WMESH-10-receive_near-12 | G0 | 59f8575a16b3bafec245993d1ab020d3ff30d465ef8ad83923bea3c7cb3955c2 | a6e2d7a03e07048a23139eb568dd474da8aa1b4091fa5dd223d70ff0a12e53d8 |
| G0-WMESH-10-receive_near-13 | G0 | 32b54a6d0b1341110024e0f4d53cb7450f1ad242a3ca7f2b257064f53b2e4e95 | 5d39d97a8a6dbc9f15e5c59053a43d081372fe67790d7ddd8dad634ee46d76e9 |
| G0-WMESH-10-negative_gt30-14 | G0 | 3f5ffc8cbbb8ccf92591fb6fd5128429f07faed133eb324043c1f6009a6dcfd2 | cadc3f6689e82e2ef65684a9576bcef2642244568deb7a7b6601acd4ccb6a14c |
| G0-WMESH-10-negative_gt30-15 | G0 | 4b882bb9e238922d3a41b2daeb2043860ee344cf43fb5b2cfe038b2e46ee4b01 | af68b1987887e57fefa91f6333f360496e0a5e833d511a5556e307bad49b9bfc |
| G0-WMESH-10-device-16 | G0 | 0ea10995f3610d3db0852420caa3b6f90f70eb0f2cfa169d3ed1b6dccf71c995 | 8bdc2bd36288d8cc2caf798ece21966e2630b49765a92fd890b1b0280dcb76e7 |
| G0-WMESH-10-device-17 | G0 | c9b58fa7fea7a02ec44f52e85e41c886e914bf73fa197c529e057269b2bc98b3 | 201acb071bd2e4f804945db48c33fa862197a1892aa63fb8018fbea6bf4a153e |
| G1-FITAP-10-ADDR-01 | G1 | 5c2d2acc8478eee5b9b945947c35da4bc4d5b23c99ad8a982a338a321a7d0aa8 | 3533e3f87baa4e1763397ddd9e4d10c70c6976d0fdec65b0af8d3a82408d5abe |
| G1-FITAP-10-ADDR-02 | G1 | 56fa8befaac6a5ec53b90dcb86b4ca73f69004f71c01d3d91638d3f739f1cef0 | 49b0912b29ccd5a15c59ee701bfc1bc9cc0516f0a8fc563c8d1e435bb51a950a |
| G1-FITAP-10-ADDR-03 | G1 | 4911e59304271e4f512606a27349b71cdad038272d31d64823e16e1db2c2adf3 | 19003e84481cabb735502d28b1116f5af373434d4c2e07ec08f641a5db17d9f9 |
manifest.json 的每项均记录原始父来源 SHA、源 DB、记录引用/行号（状态投影以原记录 SHA 代替行号）、脱敏字节 SHA、可核证字段、不可判定字段、Expected 与限制。部分旧格式 switch 212 条在实际源纯 parser 中 PARTIAL；尝试脱敏后未通过完整等价筛选，故没有伪造或发布 PARTIAL Golden。设备换机、实际跨 MAC 重用、离线 MR/MESH 跨文件关联缺少安全最小样本或明确时间身份，因此仅提供证据引用/候选，不授予 Golden 等级。
## 复测方法
用固定 V2 源码中的 syslog_facts_parser._payload_fields、v2_syslog_radio_event.classify_verified_syslog_radio_event(payload, parsed=True) 对 G0 检查 manifest.verified_fields；时间报头缺陷为单独预期失败项（保持年份与 host，不构造时区）。G1 在独立测试数据库中建立 alias 到整数身份，执行原生 AP 地址业务，再重启对账 Static/Current/History，并验证无旧身份重分配；本轮尚未运行该步骤。任何 G2 授级需 ROG VLAB 实际 Product、Raw 持久化、四库和冷读证据。
