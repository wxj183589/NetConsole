# DOT-D12-V2-REAL-DATA-ENGINEERING-BACKLOG

核验日期：2026-12-31（UTC+08:00）

V2 固定源码：9d2b3510358de1e63dd688dca97a763170a42bbb。V1 现场资产只读；本轮仅在 VLAB 执行纯 Parser、SQL 只读对账及生成脱敏材料，不进行 Product 运行或历史迁移。

## 工程问题（ROG 决策与实施；Dot 不改生产代码）
| ID/分类 | 真实证据与V1语义 | V2实现/差异 | 验收要求 |
| --- | --- | --- | --- |
| D12-01 CONFIRMED_DEFECT | D08：9693/9693 H3C报头年后主机；V1保留正确主机 | protocols.py:237–270，经 _payload_fields 年误当host、时间丢年 | G0-WMESH-09-device-01：修复后 host=DOT-HOST、时间含2026、无offset不构造时区；原文与事件类型不变 |
| D12-02 SEMANTIC_GAP | D08：V1 设备/接收按质量选择 9693/9693；杭10 1005接收/4设备 | v2_persistent_syslog_history.py:78–110、facts:279–280,437 用received_ns及稳定顺序；产品展示语义未证实 | 分别读 device、receive、业务source，跨文件并发排序稳定；ROG确认默认展示/排序，数据缺省不得捏造 |
| D12-03 DATA_GAP | D10：141743 online均exact_alias_not_found；peer无当前AP候选，local大量命中 | 事件生产与时点MAC关系需核验；当前候选不可替换历史 | 明确端点方向、event-time binding、Radio；无明确证据保持unresolved；不以local_mac直接回填 |
| D12-04 DATA_GAP | D10：杭10离线244343 unresolved，现时AP别名全部命中 | v2_cross_source_vehicle_quality.py:97–139、v2_product_runtime_mr_history.py:220支持unknown | 历史关联只用有效期；无时点关系不计算车辆质量；不以当前资源覆盖 |
| D12-05 NOT_VERIFIED | D09：736同MAC+SN+AC改址，6个G1 | persistent_fit_ap_discovery/mac_periods/controller_history/resources已有相关契约，实际owner未回放 | VLAB同设备地址变化后integer ID不变，保留旧地址历史，重启核证 |
| D12-06 DATA_GAP | D09：95/621复用候选，旧状态开始时间、DHCP租约及退役证据缺失 | 不能证明 V2 错误或实物换机；显式 predecessor 已有契约 | 新增合法时点源、主动替换事件，复用不得合并不同设备，无证明保持UNKNOWN |
| D12-07 NOT_VERIFIED | D10：四真实离线文件164261记录数与V1一致，诊断INFO/WARNING | mesh parse纯函数计数已证；字段及正式持久化非核证 | 逐字段核对RSSI/时间/Radio/行偏移；异常保留Raw；实际Product重启和历史冷读 |
| D12-08 NOT_VERIFIED | 9693/9693事件类型匹配，212 PARTIAL；专用事件与通用报头不等价 | 实际统一Scheduler/Owner/Raw/Facts/Current/History未执行 | VLAB真实脱敏重放：任务及Raw、Facts、History对账、异常排空、重启；缺失字段不能填假值 |
| D12-09 SEMANTIC_GAP | D10：显式车辆角色组本批无多MR实证，不能推导一对一 | 车辆质量契约必须允许同车同角色多设备 | 构建有明确有效期的多MR证据用例，未知关系不按名称/IP联结 |
本轮确认 1 项纯 Parser 缺陷，不把其余业务差异归为已证实代码缺陷。没有独立确认新的 CODE_GAP；应等待正式代码调用链或复现证据再分类。ROG 可立即使用 D12-01 的最小 G0 和 D09 G1；其它项按核证/数据缺口/语义决策安排，勿重复已有实现。
