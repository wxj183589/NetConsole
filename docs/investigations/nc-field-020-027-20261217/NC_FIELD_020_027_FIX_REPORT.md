# NC-FIELD-020～027 第二批现场问题修复报告

## 1. 范围与结论

本次只处理 NetConsole 旧版仓库，未修改 NetConsole-Next、Codex Bridge、Production 数据或完整真实数据根。代码在独立 Worktree 中完成，基线为：

- 仓库：D:\study\NetConsole-Workspace\NetConsole
- 基线 HEAD：36f6276b0166a176896a35a019e1e62432fc2b14
- 分支：codex-A/nc-field-020-027-20261217
- 第一批/其他会话在主仓库中的未提交修改未触碰、未暂存、未提交。

结论：020～026 已完成代码或验证范围内的修复；027 已完成逐包表移除、事件分组和底层行为保护，但大范围历史曲线仍受现有服务端分页预算约束，标记 PARTIAL。2026-12-18 已在隔离 Worktree 使用 D:\NetConsoleData-dev 的只读历史归档完成真实数据和真实 Electron 补充验收；详细证据见 [NC_FIELD_020_027_REAL_ACCEPTANCE_20261218.md](NC_FIELD_020_027_REAL_ACCEPTANCE_20261218.md)。任务总体仍为 PARTIAL，不进入正式发布。

## 2. 修复前调查与根因

### NC-FIELD-020 / 021：展示层仍使用负 RSSI 与矩形区间

GroundHistoryPlayback 通过 MrMonitoringChart 使用 mrMonitoringChartOptions。Peer 模式原先以负值 RSSI 动态决定纵轴，并用矩形表达区间，且图表主体只使用 row.rssi。后端已经保留 raw_rssi、entry_rssi、exit_rssi 和原始记录，因此根因是 Renderer 展示契约未统一，不是采集数据缺失。

修复为展示层统一转换绝对值，纵轴固定 0～100；起止 RSSI 同时存在时绘制以真实时间为宽度、以两端 RSSI 为高度的梯形。缺少端点时只绘制带端点标记的基线，不补造高度，不把梯形内部解释为连续采样。

### NC-FIELD-022 / 025：数据链路已有独立字段，风险在可见性和状态表达

Quick Ping 后端按 target_ip 保存 target_stats、原始分段和丢包区间；主用和备用地址在启动校验、采样、持久化和 DTO 中均独立。Syslog 后端同时保留 source_ip、hostname/system_name、device_time、receive_time、identity_status 和 raw_text。现有代码审计和回归测试未发现将备用地址覆盖到主地址、把来源 IP 清空或将身份未确认误报为来源缺失的写入逻辑。

本轮没有重复改写采集层，而是：

- 用现有主备独立测试证明数据边界；
- 将来源 IP 已存在但身份尚未确认的标签改为“来源 IP 已记录，身份待核实”；
- 在 Quick Ping 页面将丢包事件按 target_ip 分组；
- 保留 Syslog 详情中的来源 IP、系统名、身份和原始内容。

### NC-FIELD-023 / 026：独立 Syslog 工作区与单一大表重复承载同一能力

旧的 rail-syslog 路由加载 SyslogWorkspaceView，并与 GroundUnattendedView 内部 Syslog 页重复。共享 Syslog API、解析、存储、历史查询、详情和导出能力不依赖该独立页面。

本轮移除导航项和独立页面组件，将旧路径保留为隐藏兼容重定向，避免历史工作区恢复失败；内部页面按 MESH_ACTIVELINK_SWITCH、MESH_LINKDOWN、MESH_LINKUP、其他四类分表，仍复用原查询、筛选、排序、详情、删除、导出、分页和虚拟流式列表。

### NC-FIELD-024：解析器能力已存在，缺少现场样例回归锁定

现有解析器已从 H3C PRI 189 解析 local7/notice，按设备报文年份生成 device_time，并独立保留 receive_time；解析失败时仍保留原始文本。本轮补充了现场格式回归样例，锁定设备时间、WMESH 模块、MESH_ACTIVELINK_SWITCH、主机名及 PRI 映射。

补充验收发现：现场原始 NDJSON 的原始层记录按设计保留空的解析字段，结构化 WMESH 事件已有 device_time，但旧的历史查询 DTO 未把该字段完整传到 API/Renderer，因此界面缺失的直接根因在查询投影链路，不是 H3C 解析器不支持。已补充结构化字段传递、隔离副本重新解析和本地 UDP 回环验证；真实数据库未批量重写。

## 3. 修改文件清单

### Renderer

- apps/desktop_renderer/src/components/ground-unattended/groundRssiPresentation.ts：统一 RSSI 展示转换，缺失保持未知，不裁剪。
- apps/desktop_renderer/src/components/ground-unattended/mrMonitoringChartOptions.ts：Peer AP 0～100 坐标、梯形/缺失端点绘制和 Tooltip。
- apps/desktop_renderer/src/components/ground-unattended/GroundHistoryPlayback.vue：回放标题及切换事件 RSSI 展示。
- apps/desktop_renderer/src/components/ground-unattended/MrMonitoringDrawer.vue：复用相同 RSSI 展示规则。
- apps/desktop_renderer/src/views/rail-transit/QuickPingPage.vue：移除逐包表，丢包事件按目标 IP 分组并置于图表之后。
- apps/desktop_renderer/src/views/rail-transit/SyslogPage.vue：四类 Syslog 分表和跨表选择合并。
- apps/desktop_renderer/src/views/rail-transit/groundSyslogPresentation.ts：共享四类事件分类。
- apps/desktop_renderer/src/views/rail-transit/useGroundUnattended.ts：主表字段补充原 RSSI、Peer/链路数，并按展示层显示正值。
- apps/desktop_renderer/src/views/rail-transit/groundUnattendedLabels.ts：澄清来源 IP 与身份确认的区别。
- apps/desktop_renderer/src/router/routes.ts：独立 Syslog 页面改为隐藏兼容重定向。
- apps/desktop_renderer/src/navigation/registry.ts：删除独立 Syslog 导航项。
- apps/desktop_renderer/src/views/rail-transit/GroundUnattendedView.vue：支持兼容重定向后的 Syslog 初始页签。
- apps/desktop_renderer/src/views/rail-transit/SyslogWorkspaceView.vue：删除重复页面级组件。

### Tests

- mrMonitoringChartOptions.test.ts
- groundRssiPresentation.test.ts
- QuickPingPage.test.ts
- groundSyslogPresentation.test.ts
- SyslogPage.locale.test.ts
- GroundUnattendedView.test.ts
- navigation/registry.test.ts
- tests/test_ground_unattended_syslog_field_validation.py

## 4. 逐项验收矩阵

| 编号 | 状态 | 已完成内容 | 证据 / 限制 |
| --- | --- | --- | --- |
| NC-FIELD-020 | PASS_WITH_EVIDENCE_CAVEATS | 回放 Peer RSSI 固定 0～100，Tooltip、切换事件和 Drawer 使用同一展示规则，原始值未改写 | Renderer 单测通过；真实 Electron 和真实归档未验 |
| NC-FIELD-021 | PASS_WITH_EVIDENCE_CAVEATS | 真实时间宽度、切入/切出 RSSI 高度、梯形、缺失端点标记、Tooltip、缩放外部窗口保留 | 图表单测通过；现场大数据性能未验 |
| NC-FIELD-022 | PASS_WITH_EVIDENCE_CAVEATS | 主备 IP 数据链路审计通过，未发现覆盖或丢失；详情保留源 IP/身份状态 | 初版仅有自动化证据；真实 HZDT-09 归档对账见补充报告，存在任务中断导致统计快照与原始样本少量成功数滞后的证据限制 |
| NC-FIELD-023 | PASS_WITH_EVIDENCE_CAVEATS | 删除独立导航和页面，旧路径重定向到内部 Syslog 页，共享后端能力保留 | Renderer 路由/导航测试通过；真实旧工作区恢复未验 |
| NC-FIELD-024 | PASS_WITH_EVIDENCE_CAVEATS | H3C 年份、device_time、receive_time、PRI、WMESH 和事件名回归锁定；补齐查询 DTO 投影 | 现场归档、隔离副本重解析、UDP 回环和真实 API 已验证；未批量重写真实数据库，现场安装态仍需复核 |
| NC-FIELD-025 | PASS_WITH_EVIDENCE_CAVEATS | 来源 IP 与系统身份分开显示，待核实状态不再显示为来源缺失 | 标签/解析测试通过；现场身份冲突样本未验 |
| NC-FIELD-026 | PASS_WITH_EVIDENCE_CAVEATS | 四类独立表，主字段简化，详情保留扩展字段/原始日志；四类查询使用独立服务端 event_category、总数和分页 | 真实归档四类总数及跨页去重已验证；导出仍按现有 Syslog 原始范围契约，不宣称为四表独立导出 |
| NC-FIELD-027 | PARTIAL | 逐包表移除，曲线保留，丢包事件按目标 IP 分组并置于曲线下方，采集/存储/查询代码未改 | Renderer 测试通过；超大历史范围仍使用现有服务端 cursor/预算，实时跟随/暂停及现场内存曲线未新增完整验收 |

状态仅表示本 Worktree 的自动化和静态证据，不表示现场设备或真实开发数据已验收。

## 5. 测试与验证

### 基线

- 修复前相关 Ground Unattended Backend 测试：122 passed。
- 主仓库原有脏文件和其他会话产物未纳入本 Worktree。

### 本轮定向验证

- 初始修复报告快照：Renderer 6 个测试文件，62 passed；Python Syslog/Quick Ping 相关 4 个测试文件，82 passed。这不是本次最终汇报口径。
- 2026-12-18 Backend 定向回归：5 个测试文件，127 passed，1 skipped，1 warning。
- 2026-12-18 Renderer 定向回归：8 个测试文件，76 passed。
- Renderer vue-tsc：exit 0。
- git diff --check：通过。

真实 Electron、真实归档、UDP 回环及最终 Renderer 全量门禁的结果见补充报告。未执行安装包测试、真实设备采集和生产数据验证。

## 6. 数据、安全与性能

- 未访问或修改 D:\NetConsoleData。
- 未复制完整 Site、数据库或真实数据根。
- 未改变 Syslog 原始记录、Quick Ping 原始分段、数据库 schema 或采集器。
- 新增 RSSI 逻辑只作用于 Renderer 展示；原始 RSSI、entry/exit 字段和缺失状态不被覆盖。
- Syslog 分表只改变当前页投影，不删除底层记录；表格仍由现有分页接口提供数据，流式模式仍使用虚拟列表。
- 现有分页预算、Quick Ping 图表最多渲染点数和大日志边界未扩大；NC-FIELD-027 的连续历史范围体验需后续专门设计。
- D:\NetConsoleData-dev 仅以 READ_ONLY / Playback 模式访问；验收前后真实 HZDT-09 数据库 SHA-256 未变化。未复制完整数据根，未写入 D:\NetConsoleData。

## 7. 后续风险与建议

1. 需要在隔离测试数据和 Electron 运行环境中验收旧路径重定向、Syslog 四表、Peer 梯形和 Quick Ping 页面切换/停止时的资源释放。
2. NC-FIELD-027 需要决定“完整时间范围聚合查询”或“可视窗口按需加载”的服务端契约，避免继续依赖人工点击下一页。
3. 现场不同 H3C/MR 型号的 Syslog 文本仍需样本回归；未知格式必须保持 raw_text 和明确的 UNKNOWN 状态。
4. NC-FIELD-028～067 只在独立需求文档中登记，本轮不实施。

## 8. 2026-12-18 真实验收补充

真实数据、Electron 截图、性能采样、测试口径和剩余限制集中记录于 [NC_FIELD_020_027_REAL_ACCEPTANCE_20261218.md](NC_FIELD_020_027_REAL_ACCEPTANCE_20261218.md)。本补充不改变任务状态：PARTIAL，不合并 main，不发布正式版本。
