# AP 身份与上下文

采集提交后由 ApIdentityMapService 发布身份索引。身份解析保留实体、别名、原始 MAC 和匹配状态。MESH Peer 使用 Radio/BSSID 和 H3C 派生顺序，普通设备 MAC 与 Peer 查询有不同合同。名称冲突、MAC 冲突须保留多候选。

ApRuntimeContextService 的 Core API 提供按局点查询的版本化快照。后台合并缺失键，读取身份、设计点位和 LLDP 关系，再发布结果。端口有多候选时保留未决状态。物理接入站来自已确认的交换机归属，工程点位及其版本来自设计关联。工程方向、公里标不得用 AC 名称或物理接入站推断。

代码入口为 services/ap_identity/query_service.py、runtime_context.py 及 rail_infrastructure_router.py。跨进程消费、源变更通知和故障恢复的验收状态见 SHARED_RUNTIME_CACHE_ACCEPTANCE.md。

## 消费端与刷新

Core 按局点和 MAC 语义共享缓存。Ground 使用物理 AP、Radio 或 BSSID 的 Current AP 解析。AC Mesh-Link 使用 Peer 解析。旧 MESH 历史重投影仍按单次任务固定批次。快照最多保留 8192 个键，未命中合并到后台加载。身份、组织或设计关联版本变化触发重新生成已访问键，同版本只补未加载的键。
