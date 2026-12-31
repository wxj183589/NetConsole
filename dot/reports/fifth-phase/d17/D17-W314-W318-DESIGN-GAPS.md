# D17｜W314–W318 设计逐项审阅及遗漏

源分支 `cw/w314-w318-v2-data-architecture`，远端完整 SHA `2567dab5b56ea22057e2e671db7f268cc8844db9`；14份报告逐一读取。源接受基线 `4e326890e7ac56a7f28178f9f6d227afa01e189b`。报告 SHA-256 见 D17-READONLY-EVIDENCE.json，不改 CW 文件。

| 文件 | 核实其目标 | D17 补充/遗留 |
|---|---|---|
| W314_FIT_AP_DATABASE_SCHEMA.md | 独立 managed_devices/acs/fit_aps、radio/WLAN；绝不为普通设备 kind | 独立序列数值冲突需决策；AC 双 ID 要避免；`UNIQUE(ac_id,name)` 无条件会阻断退役同名新身份；FK 不保证在役 AC；定义级 cascade 未证明跨库历史安全；补 source binding、placement 及证据表 |
| W314_FIT_AP_IDENTITY_MODEL.md | 新 AP 独立标识，IP/名称不作身份，owner 变更显式 | 跨库裸 device_id / AC 与 AP 数值比较冲突；推荐公共身份登记表或 typed target 全量变更，二选一；无证据必须 UNKNOWN。按用户最新指示停止 DHCP/地址周期专项 |
| W314_FOUR_STORE_REFERENCE_DESIGN.md | site+AP+AC+task/session/source/generation+Raw | 区分 AC 批量 target 与每个 AP observation；generic Syslog site-scope 不要求 AP；必须记录捕获 owner/revision 而非当前 owner，避免历史重绑 |
| W314_MIGRATION_FREE_REBUILD_IMPACT.md | 新库不迁 V1，保留真实历史参考 | 当前既有 V2 根已存在，不可按文档机械重建；正式 enrollment/Windows marker/目录 pin/静态快照契约需复用；旧根及证据保全，单独新空根可复现；无权限自行删除 |
| W315_CROSS_DOMAIN_IDENTITY_MATRIX.md | 普通与 AP 跨业务身份隔离 | 补 typed source_binding、Static snapshot/lightweight pack、registry 一对一 subtype 验证及 AC ID 语义；NULL-safe 按 operation 对账（见9001纠偏） |
| W315_FOUR_STORE_CONSISTENCY_AUDIT.md | 跨库 FK 不可用、Raw-first、恢复 | 当前附加数据库事务已在 Tasks/history/dynamic rollback journal 条件下实现局部提交，不重复造系统；Static/Raw 不在该事务，仍要明确跨域状态与幂等重放 |
| W316_AC_WIRELESS_PRODUCT_BOUNDARY_AUDIT.md | AC 管理 AP，普通 API 防误伤 | 当前实际 Product 使用 DeviceManagementInventory 而非仅 V2IntegerDeviceManagementView；默认 inventory 未滤，导入文案仍显示 FIT-AP；普通退役/批退役错误已此前复现，独立表须使越界从结构不可能 |
| W316_API_RENDERER_BOUNDARY_MATRIX.md | 列表/批量/历史/optical 专用边界 | 逐条审查读/详情/档案/导入导出/组织移动/端口/普通采集 target；AC/AP typed IDs 或 registry；不要只隐藏菜单，不允许普通读写 AP，但 AC 专用页面应仍可访问 retired 历史 |
| W317_DATABASE_VERSIONING_POLICY.md | family/version、向前升级、新库不迁V1、保留 STRICT | 当前所有 store `site_meta.version=3`，大量 exact-DDL extension；需统一兼容矩阵和 root marker、static snapshot hash/family、Raw/Facts parser schema 版本，避免半分家；产品初始化时 file hash 是初始化/备份瞬时证据而非后续可变库的永久预期 hash |
| W317_V2_DATABASE_INITIALIZATION_SPEC.md | staging、四库 quick/FK、发布 ready | 新建议 `sites/<id>/...` 和 storage-manifest 需与当前可信 V2 直属 `<root>/<site_id>`、`.netconsole-v2-persistent`/additive marker、collector guard 一起明确；不得把旧 startup/storage-manifest 兼容路径恢复为正式入口。失败仅隔离 staging，保留失败证据 |
| W317_V2_DATABASE_REBUILD_RUNBOOK.md | 新根预检、失败保护、无迁移 | 列出的 `netconsole.diagnostics.storage`/`netconsole.storage.initialize-v2` 是设计命令，未在固定正式入口验证，勿执行；对 `D:\NetConsoleData-dev-v2` 实际存在的已验证资产禁止重建、本轮不启动 Product。ROG 另选独立新根演练 |
| W318_V2_ACCEPTANCE_MASTER_MATRIX.md | CODE/TEST/PRODUCT/WINDOWS/ELECTRON/GOLDEN/FIELD 分层 | 已收到 D13 新证据 `97bfdbe006ca88761f0152bad69cf3d432ebd5d1`，F200 目标 parser 9693/9693、旧两布局及 Raw 摘要通过；只能更新该 GOLDEN/parser 证据，不更新 Product/现场层。W313 总体 ten-domain 不能凭 D13 改 PASS |
| W318_V2_GATE_ABC_STATUS.md | Gate A/B/C 分离 | D17 数据 12/12 副本完整不等于 Gate B Product；真正独立 FIT-AP schema P0/P1 决策仍未关闭；Gate A/C 与 Windows 真实运行未证 |
| W318_V2_REMAINING_GAPS.md | 独立 schema、API、四库、F200 | P1-07 的 parser/Golden 全量缺口由 D13 收口，Product仍待验；W314 独立实体及新初始化未落地，不能以源码修补或改过滤证明完成。集成状态需按 W313 最新单独确认，本任务不再重复集成盘点 |

### 新增最关键遗漏及风险优先级

1. **P0 契约阻塞：** 共享整数 `device_id` 的既有引用 vs 独立数字序列；若同数字出现，generic routing/cancellation/old history 等会误命中、光衰 `ac_id<>device_id` 也误拒绝。必须统一命名空间或 typed ID 全面修订，禁止半切换。
2. **P0 Runtime：** AC 从属关系合法性不等于 owner 活动；需双侧原子校验 AC 退役与 AP 加入/改派；持久化 subtype/Raw identity、snapshot/source/registry 一致性。
3. **P0 安全：** W317 新根不复用与当前已有正式开发根冲突时，要保留并审批，使用独立 VLAB 新根模拟；不可仅因无迁移便清空旧根。Raw/历史零销毁。
4. **P1 历史回放：** RADIO/WLAN 槽位及同名退役替换、搜索/导出、AC snapshot 的多成员索引与 UNKNOWN；不把资源名称重新当身份，不新增完整 DHCP 系统。
5. **P1 检查器：** 9001 SYSLOG NULL 的旧误报本轮已更正（见独立数据核验），真正的 AP optical 缺 owner 必须保留 UNKNOWN，不以补造关系清洗。跨库检查正式 schema 要按业务 operation scope 分支。

所有文件评议为设计审计证据；不宣称独立 schema 实现、测试、产品运行、G2 或新版交付。
