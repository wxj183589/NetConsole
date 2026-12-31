# W315｜跨业务身份矩阵

基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`。矩阵描述当前代码和 W314 目标模型的差异。

| 业务 | Static 主身份 | 观测/地址 | Tasks/Raw 绑定 | Facts/Current | History 要求 | 当前判断 |
|---|---|---|---|---|---|---|
| AC | `ac_id`（当前为 `devices.device_id` kind=ac） | `address_id`/AC回包 | `site_id, ac_id, source, generation` | AC resource/mesh facts | 按 AC ID + receipt | `PARTIAL` |
| FIT-AP | 目标为独立 `fit_ap_id`；当前复用 `devices.device_id` kind=fit_ap | AC每次观测地址，非身份 | `ac_id, fit_ap_id, address_id, task/session/generation` | optical/current/resource facts 显式 AP ID 优先 | AP 身份和原始证据均可回放 | `PARTIAL / CONTRACT GAP` |
| Switch | `device_id` kind=switch | `address_id`, port | task/session/generation | port/LLDP current/facts | 端口/邻居历史 | `PARTIAL` |
| Trackside AP | AP/segment/parent 关系 | 光衰、LLDP、端口观测 | parent/child task and receipt | 关联 current/facts | 保留父子证据 | `PARTIAL` |
| MR/MESH | `device_id`、source/session | source/address/event time | MR session + generation + raw | parser facts/current | 原始日志和解析历史 | `PARTIAL` |
| Syslog | site/source/listener | received/device/event time | run/session/generation | facts/current by source | 原始报文与回放 | `PARTIAL` |
| Quick Ping | integer device + address role | probe timestamp | task/session/raw | result fact/current | result/raw history | `PARTIAL` |
| Heartbeat | integer device/source | heartbeat timestamp | scheduled task/session | current/history status | status evidence | `PARTIAL` |

## 身份错误模式

| 错误 | 必须拒绝的结果 |
|---|---|
| 两 AP 共享 IP | 合并成一条 AP 事实 |
| AP 改 IP | 创建新 AP ID |
| 新 AP 接管旧位置 | 覆盖旧 AP 历史/Current |
| 旧 generation 回写 | 覆盖当前新代次 |
| Facts 缺 Raw receipt | 发布可核证成功结果 |
| 仅有名称无整数 ID | 作为跨库唯一身份 |

## 当前代码证据

- `v2_integer_foundation.py`：`devices`、`fit_ap_ac`、FIT-AP Current/Facts 表。
- `v2_persistent_fit_ap_resources.py`：detail 入口同时要求 `ac_id/address_id/fit_ap_id`，并验证 source/generation/evidence。
- `v2_persistent_fit_ap_discovery.py`、`v2_persistent_fit_ap_mac_periods.py`：AC 归属、序列/MAC 和 assignment period 核证。
- `v2_persistent_collection_admission.py` 和 runtime modules：任务、来源、代次和 Raw 证据绑定。

## 结论

当前普通设备、AC、AP、MR、交换机都采用正整数 wire identity，执行证据绑定骨架存在；但 FIT-AP 仍和普通 devices 共享实体表，且部分 AC 资源事实以 address/JSON 作为主组织方式。W314 的独立 AP 实体和显式 AP identity 传播是后续公共 Schema 决策，不能在本审计中假定已完成。

