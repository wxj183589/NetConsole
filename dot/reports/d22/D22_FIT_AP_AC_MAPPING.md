# D22｜FIT-AP 与 AC 真实归属、观测与身份边界

**状态：AC—AP 归属结构 PASS；当前现场身份/来源/IP/Radio/WLAN/光衰证据 PARTIAL 或 UNKNOWN；新 Schema Product NOT VERIFIED。**

本轮以用户最新明确裁决为准：`devices` 和 `fit_ap_devices` 两张独立业务表各自签发整数主键，二者同号允许；必须使用 `(site_scope, target_kind, target_id)` 的类型化引用，结合父关系/来源/任务作用域进行校验。**旧 D20-PRE/D21 的统一 ID/复杂 CONTROL 推荐不再作为实施前置**；不得保留第二个登记表用于强制全局编号，不迁移或改造旧历史库，不研究 DHCP 地址周期。主线 `4bde678191d2451ed9ec055d6448d7e710719b84` 现有设计仍是旧 B215/B216 提案，先前代码仍使用旧混表；本报告仅核对既有数据支持的边界，不宣布用户新方案已落地。

## 1. AC 作为管理及采集主体，AP 为独立实体与观测对象

| 证据 | 杭9 | 杭10 | 对新 schema 的约束 |
|---|---:|---:|---|
| 旧 ordinary 设备（含 AC） | 117 | 76 | 新普通表只容纳 ordinary，AC 作为 kind=ac 的普通设备 |
| 旧 FIT-AP | 683 | 950 | AP 独立，不在 ordinary CRUD／普通设备列表中 |
| AC 数 | 3 | 3 | 各自为普通设备，不共享 AP 域 ID 类型 |
| AC 下 AP 分布 | 0/189/494 | 0/0/950 | 每份隔离结构均存在 0 AP 的 AC；允许关系空集，但不得推定现场成功零库存 |
| fit_ap_ac 旧已证关联 | 683 | 950 | 以明确 AC 归属作为业务关系，不按 AP 名称/IP 查到某 AC 后猜测 |
| AP owner 缺失、错误关系类型、在役 AP 归退役 AC | 0/0/0 | 0/0/0 | 仅对应旧静态快照，不能扩展到现役或历史 |
| AP 独立地址、源绑定、组织/区段、端口 | 均 0 | 均 0 | 不要求 AP 地址记录为实体注册/身份主键；不虚构来源、拓扑和端口 |

E1/E2 对应 D17 已核证既有隔离快照；不新读原库，不重复计数。E6/E7 是 G1 两条 AC 样本：各包含同一 AC-A 的 FIT-AP-A、FIT-AP-B 两个不同物理证据 alias/serial_alias，且 ordinary membership=false。**这些是关系和语义 Expected，不是新 schema 中实际 Numeric ID 或 AC CLI 报文。** 同样的脱敏 alias 在两线独立样本里不能被拼接成跨局点同一设备。两组按局点分别对照，不能借名称、MAC、SN 或 IP 产生全局身份／跨局点归属。

新 schema 中 AP 自身整数主键只在 AP 域唯一，普通 AC 主键只在 ordinary 域唯一。AC—AP 父关系应明确 `fit_ap_devices.ac_id` 指向 `devices.device_id` 且验证 kind=ac、在役/有效。当确认 parent 不存在、冲突或不在役，不编造 AC 名称或数字；不产生 confirmed 活跃归属，保留未决原事实与原因。对于 9001（独立来源未知站点）仅保留旧无父 AP 的 UNKNOWN 事实，不强行赋设备/归属，不进入杭9/10 数据 Expected。

## 2. 去重与同号边界

- **正常合法同号**：新的独立域可出现普通 `device_id=N` 与 `fit_ap_id=N`，这不是重复实体，也不是 FK 违规；同域/同局点重复 PK 不允许。所有跨域消费者显式带 kind + id，并验证父链、角色和适用上下文。不得用 数值相等/不等 作为实体相同/不同的替代检查。
- **AC 子关系**：AC 操作以普通 DEVICE/ac 作为采集与管理端；清单按一项 AC Task 执行，每一 AP 行仅观察对象；不能为每一行伪造 AP Task 以迎合 ID。单次观察须与原 AC、原 Task/Session 和 Raw receipt 对齐。只有经核证才建立 AP 归属；不同 AC 的候选冲突保持 AMBIGUOUS/UNRESOLVED，不按当前地址抢占归属。
- **确认的冲突 vs UNKNOWN**：E1 旧两线名称分组重复为 0，不证明永久无重名或无物理重复。E3 中杭9 1,349 条 ambiguous/duplicate_exact_alias 的多个不同物理 MAC/SN 候选冲突，确认的是关联冲突，不是待删除重复设备。杭10 244,343 条 unresolved 有唯一派生 alias、缺实际 Radio 证据；杭9 3,015 条无候选，也不能证明实体已经消失。917,630 条 matched 只是存储的 AP MAC 和唯一当前派生候选一致，不代表事件时间的真实身份。当前名称、IP、序列号或派生 MAC 均不能变成跨域/历史主身份。
- **用户设计决策已改变**：此前 D21 基线 P1 的 `fit_ap_ac CHECK(fit_ap_id<>ac_id)`、P2 的 `IntegerFitApRequest` 明确拒绝两整数同号，且来源局部 ID 不得相同。这些是旧混表共享数字域约束；新设计不得继续按数字值判断 AC 与 AP 是否同一实体。应替换为分域 FK/typed target 校验与各自作用域的来源映射。当前源码未落实相应改造，因此列为 P0 契约适配事项（不是本报告改代码）。

## 3. IP、光衰、Radio/WLAN 与现场证据边界

| 字段/运行环节 | 已有可证明 | 新验收断言与限制 |
|---|---|---|
| AP 本次 IP | 两线既有设备快照中 AP 管理地址 0；两 G1 AC 样本无真实 AC 原报文。 | 通过当前 AC 的 `dis wlan ap all`（源码某些使用 `display wlan ap all`）观察得到最新 AP IP，用于本次核证和直接光衰端点。缺有效观察/未知 IP 不伪造或借 AC 普通地址，直接任务拒绝/等待重采。AP IP 不作为实体主键，不新增 AP 地址实体、DHCP 租约或代次。无法断言所有现场版本命令都返回确定的、可拨通的 IP。 |
| AC 主体 | 已核证 6 个普通 AC 与各站 AP 的静态关系；具体身份仍保留脱敏。 | AC collector 自身普通设备地址 role 保持原契约且在 AC scope 验证；AP Subject 必须有独立域 ID 及所属 AC 的观察出处。不可拿 AC 设备地址代替 AP 地址，也不可把 AC task target 直接当 AP target。 |
| 光衰 | 源 P3 325–375 的旧 native optical 原回执仍使用 item.device_id、address_id、role 与 SourceDeviceKey；P2 仍查询 AP 管理地址和两端旧 source binding；D17 两线没有 AP 地址/来源绑定。 | 新模型要改为 typed AP subject + 原 AC 精确观察提供的本次 IP；只在直接 AP 连接操作冻结合法端点。使用独立操作类型区分 AC 中介观察与 AP 直接连接，按原 Task/Session/Raw 引用与当前可派发条件校验。旧光衰 address_id 字段不能原样成为新 AP 必填条件。真实 AP 侧/交换机侧功率值、时间及原始协议输出尚未核证，不作为新 Product Expected。 |
| Radio 关联 | E3 D18 的 alias 分析表明所有离线 peer MAC 未命中实际当前/历史 Radio 证据；在线 peer/local 必须保留原两端及各自状态。E8 manifest 标记真实 online MR raw protocol 与 AC dis wlan ap all raw coverage 未测试。 | Radio 绑定应带 AP 类型化父身份及资源局部作用域（必要时原名/编号、证据时点），不同 AP 的同 radio index 不可视为同一资源；当前/历史 BSSID、采样数据缺失维持 UNKNOWN，不能从 derived alias 自动确定 Radio。 |
| WLAN | 没有能验证稳定 WLAN 主键或历史 SSID/Radio 真值的完整协议证据。 | WLAN 为 AP/Radio 子资源（按实际证据与用户业务设计），其 key/作用域与实体数字域区分，名称/SSID 仅属性，原始命令输出与解析字段需实际新 Product 记录。缺失可按产品语义保持未知不能伪造。 |
| 位置/历史 | D18 的历史 matched 候选并不能证明站点/区间/实际 Radio，且旧 AP 归属无时间历史实测。 | 当前 AC 与历史归属需明确区别，不因当前设备同号/同名推断历史。History 保存原时点、来源、类型化目标及未决状态；不能回写今日 AC 或拓扑，退役/改派不自动迁改历史。 |

## 4. 独立域落地后的 ROG 验收顺序

1. 先验 schema 与 typed edges：普通 device 和 AP 分表独立分配，合法同号 case 正常运行；错误类型/局点/AC scope 不能因裸数字命中通过；所有普通 CRUD 不显示/不编辑 AP。不要为证明同号场景要求真实数据出现特定数字，合成负例由 ROG 独立验收，本轮不创建夹具。
2. 再验 AC 清单/归属：两组 AC G1 作为结构对账、两站快照的普通/AP 数及 AC 分布作为历史参考；测试清单必须包括实际完整命令回显、拒绝/截断/取消及合法空清单。零子 AP 结构不能当作完整现场空清单证据；未知/歧义行只留原事实与 reason；不能基于现有 V1/V2 快照直接签发新正式 ID 或迁移。
3. 验 AP 直接连接与观测链：本次 AC 采集的最新已核证 AP IP、明确相应 parent/type/scope、当次原始证据、Task/Session、Raw receipt 与光衰事实准确对应；不存在有效连接端点不发任务，不更换成 AC 地址，不维护 DHCP 历史。
4. Radio/WLAN/历史关联可按真实观测的字段逐步验收。D18 反例要求 peer/local 明确分栏、候选/实际身份/拓扑状态独立；UNRESOLVED/AMBIGUOUS、历史 topology/Radio UNKNOWN 不消除。缺完整真实报文/Radio/光衰原始记录保留 NOT VERIFIED，等待 ROG 真实 VLAB；不编造 G2。

结论：现有证据支持“独立 AP 业务实体与普通 AC 父关系”的核心语义，**不支持旧混表共享 ID 作为必要前提，也不提供任意具体数值 ID 新库 Expected**。最新分域模型完整采用 typed target 并清理旧同号拒绝、地址强制、旧 source binding 假设后可进行隔离实现验证，Product 实际通过须等待 ROG。D22 无原始数据读取、无 DB/schema/生产代码更改、无新夹具。真实现场、Windows、Raw/History 冷读均 NOT VERIFIED。

## 5. 来源索引

来源固定在 D17/D18/D19 附录证据及当前主线源码/设计，以下为本轮 Git blob 实际 SHA256，未重扫任何历史资产。

| ID | Commit | Path | Git blob SHA-1 | SHA-256 | Bytes |
|---|---|---|---|---|---:|
| E1 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json` | `0df851f6c694bd41d54fc6ba175521b6ff0becc3` | `77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba` | 40869 |
| E2 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/fifth-phase/d17/D17-DATA-OWNERSHIP-VERIFICATION.md` | `f5ed0cc672fabf8815a7a5ed22c6235400c46534` | `71759a7ef6de47fd7d74d015ac22d514b49cedddc6af22d7bdaf88488ce3ee0b` | 5713 |
| E3 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/reports/DOT-D18-MR-MESH-DATA-QUALITY-AUDIT.md` | `b0d2d324a8fdfcd0dab4e1823702a43a5c62ce21` | `16d07c52447af619d5da2faafa21c50227e116192e401e3125f0983d9e70b14a` | 10486 |
| E4 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-MR-MESH-EVIDENCE.json` | `ee5d9c90febadee486830128d8eb28f0924adce4` | `59f4e57fbc7323af29b5cdb9fc3bbe3d8a153e97e444f1029add8e9946d375a5` | 22401 |
| E5 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d18/D18-RELATION-SAMPLES.json` | `8d4074aef66ba33c8a2c9191f6c5928ba79eb5f2` | `5c977495c625d16e2129a591b8bf9610378e3e81b2ea6e2bfcf66e247cb4c8dd` | 26194 |
| E6 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-09-TWO-FITAP.json` | `6c1fe2c85438f177fcd1b666080722f591c76828` | `6f2a280e6b0423215c3329e5d0f4136c58408bfb13d9b512d19545c648cb4036` | 650 |
| E7 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/samples/G1-D19-AC-10-TWO-FITAP.json` | `4196fc6c971c81502df846028e924c74b1f95f80` | `313eddf724934c9b02882d5df0e3c1de4d2d61cee112673b145fd7bf6f9c5d7c` | 650 |
| E8 | `d86cf8040734bf9f3c228eec638491f8c60eccb3` | `dot/datasets/fifth-phase/d19/D19-GOLDEN-MANIFEST.json` | `3c88a8620d9d8448c52438f6418546230f6cc8f9` | `2bc46129f9b0c59a3ad86f23095c604d361e44edf1043ba53ec00b9f1b351191` | 90382 |
| S1 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `docs/architecture/netconsole-v2/FIT-AP-ISSUANCE-RECOVERY-CONTRACT.md` | `02d887839efb480df2746c466de0b91015368053` | `5c4e823c2e010f01e808decee75da6c238b910234f874a6ff3324e150e969b5f` | 21745 |
| P1 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/repositories/v2_integer_foundation.py` | `b5366feed553fd2446ab5f9f5179651855c2b033` | `f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39` | 188636 |
| P2 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/repositories/v2_persistent_fit_ap_target.py` | `fbfc578142f7868e77bc5d0055e4e116e84b3755` | `d04485900ba26ab5574a2f55f9bbffb5475a57b434286392aaf9cd54bcae139c` | 3367 |
| P3 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_optical.py` | `dbfa270777541c3ab7b8ff88a59df3a157ca8179` | `a5005a37bd995c418ce20b86d5f7e4054f8d0eee68b9859f6c435d8d8268899f` | 25636 |
| P4 | `4bde678191d2451ed9ec055d6448d7e710719b84` | `src/netconsole/application/rail_transit/v2_persistent_fit_ap_resources.py` | `4b0a993365e76ff349ba6e38934d919613ba873a` | `f1d821608a266a226c00ebf887bca62d6aa06cea1348ab6035d255556b6f7534` | 19989 |
