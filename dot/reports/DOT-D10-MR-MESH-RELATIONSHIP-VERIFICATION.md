# DOT-D10-MR-MESH-RELATIONSHIP-VERIFICATION

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 1. 规模纠正与关系
在线链路实际 32,242+109,501＝**141,743**，不是 1,714,743；离线解析链路独立统计 82,282+1,084,055＝1,166,337。二者不能合并推断事件数。24 个离线解析数据库；杭10第二轮 13 个部分完整索引、1 个不可读索引。不能以文件名联结。
| 来源 | MR profile显式UUID/存在设备 | WMESH设备UUID/存在设备 | 二者精确重叠 | 显式车辆角色组 | 同组多设备实证 |
| --- | --- | --- | --- | --- | --- |
| E09-archive | 2/2 | 6/6 | 2 | 6 | 0 |
| E10-archive | 3/3 | 2/2 | 1 | 2 | 0 |
离线 source_files.mr_id 显式命中 profile：5/5 与 18/18。该子样本未观察到同角色多 UUID，不代表车辆与 MR 一对一。身份关系图（箭头代表需明确键或事件时有效关系，而非必然匹配）：

车辆 --车辆ID+角色+有效期--> MR设备 --设备ID+radio--> Radio --事件时 BSSID/MAC+有效期--> AP --当时资源关系--> 站点/区间/方向
原始文件 SHA+行/偏移+会话 --> 在线事件或离线链路 --> 关系结果及 unresolved 原因 --> History/回放

## 2. 线上 unresolved 根因及关键字段
| 来源 | 所有在线链路 | exact_alias_not_found | peer 当前唯一AP命中 | local 当前唯一/多义/无 | matched_ap_mac 非空 |
| --- | --- | --- | --- | --- | --- |
| E09-archive | 32242 | 32242 | 0 | 32182/22/38 | 0 |
| E10-archive | 109501 | 109501 | 0 | 109501/0/0 | 0 |
peer/current alias 均无匹配；local/current alias 候选大量命中，Radio 精确候选均为0。这个观测提示字段域/方向需核验；**现时 alias 不证明历史时点**，禁止简单用 local_mac 替换 peer_mac、依据名称或 IP 回填。在线表未持久化的车辆/Radio/区间应和其他数据库显式有效关系分别核验。
| 来源 | 离线 matched | unresolved | ambiguous | 当前唯一关联候选 |
| --- | --- | --- | --- | --- |
| E09-archive | 77918 | 3015 | 1349 | 77918 |
| E10-archive | 839712 | 244343 | 0 | 1084055 |
杭10 当前候选全部命中但历史 244,343 unresolved，不能事后把当前 AP 或 Radio 关联当作历史正确 Expected。区分源未包含关系、历史缺失、多义、无匹配、索引不可读，而非填默认值。
## 3. 字段字典（最小复测契约）
| 字段/证据 | 粒度 | 用途/限制 |
| --- | --- | --- |
| source_files.mr_id | 文件→profile | 明确本地 profile，不等价现行整数ID |
| profile.device_uuid / WMESH device_uuid | V1历史身份 | 仅源证据；V2需独立整数映射 |
| train / role / radio | 设备/角色/Radio | 角色可重复，须显式有效期 |
| peer_mac / local_mac / matched_ap_mac | 链路端点 | 方向与语义区别；不互换；缺失保持 null |
| identity_reason | 单链路 | exact_alias_not_found 等，保留多义与缺失 |
| sample_time / received_at | 记录 | 与报文时间区分；见 D08 |
| source_line / raw offset / source SHA | 原始记录 | 跨文件重放及证据定位，非名称联结 |
| station / section / direction | 当时关系 | 按有效期查找，未知不推断位置 |
| RSSI / radio mode / state | 观测 | 实测与缺失值分开，单位按协议 |

## 4. V2 纯 Parser 真实文件核验
| 来源 | 原始文件 SHA-256 | V1记录 | V2记录 | 诊断数 | 严重级别 |
| --- | --- | --- | --- | --- | --- |
| E09-archive | c453269e4737c27af13c0b9decd87395bd41a94d49d72d8ab27b99c5195513f3 | 419 | 419 | 42111 | {'INFO': 42111} |
| E09-archive | 65f4b78957d28df502ce0171d98bd9b71da78a8f0bf098efce332b53415d28a3 | 38786 | 38786 | 1242 | {'INFO': 1242} |
| E10-archive | def185f8983b98bc0f32ef39302a21df28602c2cf5daaa951cbb4fd76dc76377 | 115407 | 115407 | 762 | {'INFO': 706, 'WARNING': 56} |
| E10-archive | 0e36276706f1b5ae75774f8710a49ed5ec10a8ad3ea2bf2b57926b2a4ecee0c2 | 9649 | 9649 | 223 | {'INFO': 223} |
四个精确 SHA 匹配原始文件、派生记录数全部与 V1 一致（164,261 条）。诊断数量仅是 Parser 输出，不等同数据损坏；未完成逐字段和四库对账，无法声称全量语义一致。未安全脱敏独立离线帧，故本轮不发布离线 Golden 文件。代码参考 src/netconsole/backend/v2_cross_source_vehicle_quality.py:97–139 的 event-time Radio/BSSID 缺失时 unknown；v2_product_runtime_mr_history.py:220 历史回退 unknown；repositories/v2_persistent_fit_ap_mac_periods.py:258 的时点关联。真实 VLAB Product/Raw/Facts/History 仍待验收。
