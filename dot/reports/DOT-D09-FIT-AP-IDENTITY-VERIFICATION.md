# DOT-D09-FIT-AP-IDENTITY-VERIFICATION

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 全部 736 组状态对账（按实际局点纠正输入次序）
| 现场包 | 变化记录 | D06引用一致 | MAC与SN一致 | 前后明确 AC 相同 | 跨MAC历史IP复用候选 |
| --- | --- | --- | --- | --- | --- |
| E09-archive | 97 | 97 | 97 | 97 | 95 |
| E10-archive | 639 | 639 | 639 | 639 | 621 |
D06 记录引用逐一匹配、缺失/新增均为零；AP 历史没有多 AC ID 记录。变化来自已存档的前后状态，不等价于 DHCP 租约实测；记录的 changed_at 不代表旧状态开始时间。未发现可确定同一时刻多 MAC 占用同地址的证据。不得将 IP 变化行数/跨MAC候选数解释为实际换机数或冲突次数。

## 四种场景
- 同设备改 IP：736 条同 MAC、SN 和明确 AC 的变更，支持保持同一整数设备身份、记录旧地址历史，不推导新设备。DHCP 与静态改址的实际分配来源、租期：UNKNOWN。
- 不同设备复用 IP：95/621 组历史跨 MAC 候选；无旧状态有效时间，无法确认同时冲突或具体复用时间；不同 MAC 不应仅凭 IP 合并。
- 原设备退役、新设备替换：本批无明确退役、换机和位置接管时间的成对证据；UNKNOWN，不能制造 G1。若以后有明确 predecessor/retired 证据，新设备分配独立身份，位置继承不继承旧历史身份。
- 历史不足：旧地址开始、租约、退役时间、位置接管、完整角色均 UNKNOWN；空值保留，不虚构。
## 现有 V2 契约
src/netconsole/repositories/v2_persistent_fit_ap_discovery.py:46–77,104–114,156 有显式 predecessor 和物理位置继承；v2_persistent_fit_ap_mac_periods.py:258 有时点 MAC 周期查询；v2_persistent_fit_ap_controller_history.py:41,103,129；v2_persistent_fit_ap_resources.py:138,169,221,328 有资源及历史边界。测试文件 test_v2_fit_ap_dhcp_publication_recovery.py / test_v2_fit_ap_retired_dhcp_replay.py 已存在，本轮未运行正式四库业务，不重复开发。6 个 G1 脱敏状态投影可用于 owner/静态资源测试，实际 V2 integer ID、Current/History 事务及重启是 NOT_VERIFIED。
| G1 ID | 记录引用 | 源状态 SHA-256 | 原始库 SHA-256 |
| --- | --- | --- | --- |
| G1-FITAP-09-ADDR-01 | 51ecbce52307695fa67e9e5e5b7f6c6fd55ec7b4839ec4df05836662043399de | c04cc49c0f1a2476510db2f1bbec82a5c2001111deb1c6f0f622d9dca70f9fe6 | 162bfffb74099677aba0040deba197d8d8473cf70a68c5d179b9cc9e9788188b |
| G1-FITAP-09-ADDR-02 | 82fd7573898f6c9ac06f22bc62b7ebb702ed62b10e8049f7268dbb419bedfc13 | c924f0ad5345104b730e0fb062d0414f380e9511edfbee5287b5bfe2477d4f86 | 162bfffb74099677aba0040deba197d8d8473cf70a68c5d179b9cc9e9788188b |
| G1-FITAP-09-ADDR-03 | c2b6015ca9ad5f83837216c6048589f25ef97a7d711a2d7dfa214f2722874aa1 | f1602a4a5e208ebf0eb5a370b6b30ef54a8f2f8a357cc9e0bed6d511262ad354 | 162bfffb74099677aba0040deba197d8d8473cf70a68c5d179b9cc9e9788188b |
| G1-FITAP-10-ADDR-01 | 3533e3f87baa4e1763397ddd9e4d10c70c6976d0fdec65b0af8d3a82408d5abe | 302a692058e1857ed3be79ff2f34c03b6efb3764bf178bdabf81e8c996d5233e | 70dbc9680db9cfcae492b51cd3949a45bb58b77d40ccbe537041c7d95b5dfe2f |
| G1-FITAP-10-ADDR-02 | 49b0912b29ccd5a15c59ee701bfc1bc9cc0516f0a8fc563c8d1e435bb51a950a | c800a5b771a022a819adce0e95a55c657b188b198fa24f9409a66c10e7b7d204 | 70dbc9680db9cfcae492b51cd3949a45bb58b77d40ccbe537041c7d95b5dfe2f |
| G1-FITAP-10-ADDR-03 | 19003e84481cabb735502d28b1116f5af373434d4c2e07ec08f641a5db17d9f9 | 870549dfa65ab3d37a494aac4e60983b57e2eff14b2e97dced20f190239a6dfa | 70dbc9680db9cfcae492b51cd3949a45bb58b77d40ccbe537041c7d95b5dfe2f |
