# D17｜交 ROG 实施及验收清单（不执行）

本轮 Dot 的任务已完成证据调查及设计建议，不修改公共四库契约或正式实现。D20 等 ROG 提供 VLAB Product 证据后另行审计。

| 顺序 | 实施职责与验收条件 | 当前状态 |
|---|---|---|
| 0 | 冻结最新 nc-v2 SHA、与 CW 2567dab5 和 D17 证据绑定；ROG 确认 scope root/installation、公共 ID 方案（A global registry vs B typed independent sequences）及 AC subtype 单一身份；确定 schema family/version/DTO/Raw 版本兼容。 | BLOCKED 公共契约待决策 |
| 1 | 核准现有 v3 与新 schema family 的初始化/拒绝旧混合库；实际 Product enrollment/Windows native pins、staging、marker/collector guard、site id/direct directory layout 统一。独立授权空 VLAB 根；已存在的开发根须备份保全，未经批准不重建。四库空创建 quick_check、FK、schema fingerprint、root/site/版本；异常注入恢复；V1零依赖。 | NOT VERIFIED |
| 2 | 实现独立普通设备、AC subtype、AP 实体，AP Radio/WLAN/placement/source binding/metadata 独立明确。AP ID 不属于普通库存/普通表；正整数、唯一、合法 AC subtype、活动 AC owner、关系缺失拒绝、反向 registry 恰有一实体。新空库无 AP 混合 `devices.kind='fit_ap'`；不以 view/过滤替代物理隔离。 | NOT IMPLEMENTED |
| 3 | 生命周期验收：AP 在 AC 专用入口登记/修改/改派（expected owner + revision）；AC 含活动 AP 时拒绝普通退休；同 AC 重名/同名换机按 ID+真实证据区分，不能写入旧 AP 历史；退役软删除，历史可回查；未知 AC 或不明确 predecessor 留 UNKNOWN，拒绝伪造。普通设备名单/筛选/档案导出/新增/更新/批量/组织移动/退役/导入/普通采集 target 均对 AP 不可达；AC 子页面和专用历史入口仍正常。 | NOT VERIFIED |
| 4 | 静态数据对账：若使用经过授权的脱敏 Golden/static fixture，杭9(117普通+683 AP,3 AC,owner distribution 0/189/494)、杭10(76普通+950 AP,3 AC,0/0/950) 地面证据分别重建为独立新实体，仅当来源和业务真值明确时使用，不自动迁移任何正式旧库。缺失的 org/segment/source/AP 管理地址保持 UNKNOWN；9001 1 AP/no AC/no profile 仅作为反例，不能当现场 expected，不捏造、删历史。 | DATA 静态证据 PASS，Product fixture 待建 |
| 5 | 任务/Raw/Facts/Current/History：使用统一 Scheduler，AC 批次和 AP 单任务显式 target 类型 + AC at capture/owner revision。Raw receipt hash+size/typed item mapping，History/index 的 task/session/source/generation；同一原始 receipt 重放不重复，receipt 不匹配拒绝，stale/失败/取消不能覆盖有效 Current；捕获时期归属历史可查。跨库保留现有 ATTACH DELETE 模式局部 commit 并核证完整恢复边界。SYSLOG site-scope 五 NULL 合法，不误报。 | NOT VERIFIED (D20) |
| 6 | Failure 注入：初始化半途、schema mismatch、Raw 写失败、parse failure、lock/commit busy、terminal task crash、stop/drain unconfirmed、Raw成功但 DB未写、重启重放、关联更新与采集并发冲突、退役回放、同数值错实体类型/错误局点/错误 AC/旧 generation。对账必须零幽灵成功、非重复事实、Raw SHA保留、资源释放及旧 Current 不被坏数据覆盖。 | NOT VERIFIED |
| 7 | 正式 Electron/Windows 原生 GUI 在同一 SHA/build 的独立 root 发起 AP 相关功能，实际 Raw/Facts/Current/History 重启冷读、任务停止/资源句柄释放、源证据回读。D13 F200 只作 parser evidence（9693/9693、2布局），不能代替 Product 新模型。检查两旧线不恢复旧 V1/UUID/双写路径。 | NOT VERIFIED |
| 8 | ROG 输出正式 Git SHA、测试日志/manifest、DB 和 Raw 校验值及闭环结果；Dot 接收 D20 实际证据，核对 Product 入口、任务、Raw、Facts、History、停止/新进程冷读/恢复，不冒充现场/RC1/G2。 | WAIT_ROG |

**建议提交策略（仅 ROG 决策）：** 第一批公共 schema 及新根版本/失败边界，第二批 Static/Catalog/API 精确实体边界，第三批统一采集/跨库 typed reference/冷读，第四批 Product Windows 实机联合验收；不能用统计数字、旧测试或单纯 UI 过滤当独立实体验收。不得在此阶段引入 DHCP/IP 周期研究、旧 V1 迁移或双写。
