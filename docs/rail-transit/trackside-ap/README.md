# 轨旁 AP

本目录维护轨旁 AP 业务快照、导出冻结、WPS 同步和 ZTE 交换机适配规则。基础资料所有权、逐站规划和 Identity 解析分别以 [基础资料](../base-data/README.md)、[轨旁 AP 领域模型](../TRACKSIDE_AP_DOMAIN_MODEL.md)和 [AP Identity](../../AP_IDENTITY.md) 为准。

V2 四库、整数身份、LLDP/Identity 证据和统一采集的总边界见[当前生产运行模型](../../architecture/netconsole-v2/V2-CURRENT-PRODUCTION.md)。本目录内以 UUID 命名的字段和阶段文件是领域兼容/历史证据，不能重新定义 V2 主键。

- [业务只读快照](./BUSINESS_SNAPSHOT.md)
- [FIT-AP LLDP Canonical State 规范](./LLDP_CANONICAL_STATE_SPEC.md)
- [光衰问题事件历史](./AP_OPTICAL_TREATMENT_EVENT_HISTORY.md)
- [WPS 同步](./WPS_SYNC.md)
- [ZTE 交换机适配](./ZTE_SWITCH_ADAPTER.md)
