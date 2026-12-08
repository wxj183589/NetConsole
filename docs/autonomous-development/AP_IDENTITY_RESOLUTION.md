# AP 身份、物理端点及工程归属

AC 采集成功后调用 ApIdentityMapService.ensure_index。查询按局点隔离，支持 MAC、序列号、AP ID、AC 加配置名称。Peer AP MAC、显式 Radio/BSSID、H3C 派生 Radio 和唯一别名依次提供证据。多候选返回冲突状态。物理接入站由 LLDP 邻居和交换机组织关系投影，设计区间、方向和公里标来自已确认的工程归属。

d8071545 修复接入站匹配状态和设计关联变化后的旧键失效。两客户端与独立 Core 通过产品 HTTP 接口复测改名、MAC 变化、AC 迁移、LLDP 和设计变更、切站返回、进程重启，40 项定向通过。观测中 AC/LLDP 更新约 5 秒可见，工程变更 189 ms。该多进程测试关闭 lifespan，驻留任务启动恢复单独验收。

8,192 个并发热查询的结果、SQL trace 和 CPU/工作集见 DATABASE_QUERY_PERFORMANCE.md。

## 2026-12-08 设备 LLDP 身份与物理接入

在每个局点库的一次发现批次内，DeviceIdentityResolver 批量读取设备 MAC、序列号和带类型的 Chassis ID 到 UUID 的映射。已绑定的 Chassis ID 在后续观测和重启后仍可使用。证据指向多个 UUID 时保留未关联的观测。设备改名、管理 IP、描述和远端端口变化保留为动态属性。设备名称不参与这一身份判定。

AP 当前物理接入、站点投影和 AC 当前邻居匹配只采用存在的邻居。设备 LLDP 详情仍可查询消失端口的最后快照。SQLite 回归见 `test_lldp_discovery_identity.py` 和 `test_ap_identity_index.py`。设备发现批次的内存索引与 Core Service 的 AP 身份服务有不同生命周期。
