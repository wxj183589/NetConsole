# AC 管理页面

普通 AC 详情提供受控的名称编辑，复用设备库存写入能力、元数据快照冲突保护和独立读回；成功后更新当前 AC 详情及目录名称，失败或结果未确认不提示成功。此入口不编辑类型、组织或管理地址，不用于独立 FIT v4 实体；未获得正式写能力时禁用。

独立 FIT-AP 目录详情按局点、启动、AC 与 FIT_AP 精确身份读取已登记的 Static Radio／WLAN ID，每页最多100项，可分别翻页。登记身份不代表在线、启用或实时观测；缺能力、归属变化及读取失败显示未知，不回退同号普通设备或旧 AC 观察快照。该入口不提供子资源写入，也不代表四库观测／历史闭环已验收。

V2 正式 AC/FIT-AP 批量采集保留每个目标的管理地址、角色、终态及原因。启动未确认时，若回执带有批次 ID，首次状态读取和失败后的重试均要求同一局点、启动和批次 ID 一致。“本次证据”按所选行的局点、启动、批次、任务和会话读取，仅在任务终态与本行一致且收据校验通过时预览该次采集的逐命令原始回显。已核证的可选命令回显为空时，仍可查看同一收据内其他命令的回显。失败、取消或未确认的行保留批次原因，无法核证的回显不显示。停止回读会保留已完成目标的批次结果，且不会替换操作员已打开的 History 目标。“地址历史”继续提供同一管理地址的历史浏览。

本目录呈现 AC/FIT-AP 资源、只读光衰观测和受控操作页面；业务查询、写操作和任务由 Python Service/API 提供。列车 Mesh-Link 在线监控已归入轨道交通，不得恢复独立 AC 页面。

V2 FIT-AP 详情的主用、备用管理地址各自提供“查看光衰历史”。该入口直接读取所选地址的历史，AP 或所属 AC 退役后仍可使用。本机历史的“采集时 AC ID”来自该次采集核证的 Raw 收据，与当时的管理地址及主备角色一并展示。缺少该字段的回执显示“未报告”。

V2 设备档案可从 AC 的“查看历史地址”打开结构化状态历史，或按 AP MAC 查询连接记录。该入口按历史 AC 与地址身份查询，连接记录核对原主备角色和 IP，Raw 继续按当次任务、会话及回执校验。默认时间窗截止于地址关闭时刻，可选择更早的截止日期。

V2 已保存的 AC/FIT-AP 资源快照支持按报告名称、IP 或 MAC 搜索，并与 AP 分组组合筛选。查询按选定 AC 和管理地址的快照分页，包含已观察但尚未登记的 AP，导出仍使用完整快照。

更换所属 AC 后，单台 FIT-AP 的当前资源详情等待相同归属代次的核证观测。详情显示未知期间，仍可查看既有资源快照和历史。

主要入口为 `AcManagementView.vue` 和对等页面。修改字段或操作流程时检查 API/Store、权限和 Feature key，并运行本目录测试。

页面顶部 AC 写动作只提交 `persist_auto_ap` / `enable_ap_remote_login` 语义 ID，并使用后端动作计划完成固定命令预览、二次确认、任务执行和审计；`confirm_token` 不渲染、不写日志，`localStorage` 只保存 `plan_id`。当前 DTO/确认 client 仍让 Renderer 在内存中接收并回传 Token，这是待收紧的已知边界，不能据现有 UI 测试宣称前端从未接收 Token。动作任务与资源刷新任务使用独立 Store 状态，并按 `target_id` 只锁定当前冲突 AC。

FIT-AP OmniPeek 入口提交当前 AC、勾选 AP UUID、数据源/内容/颜色和稳定 `item_key` 选择，预览走普通 Job，`.nam` 生成走 Export Process；Vue 不生成 XML。行右键菜单使用 `NcDataTable` 的类型安全菜单模型，外部终端只提交 AP、AC 和受控终端类型，Browser 模式禁用，程序路径、启动参数、协议、端口、用户名和密码不得进入 Renderer。AC 管理、轨旁 AP 业务和设备管理共用 `apps/desktop_renderer/src/composables/useExternalTerminalLauncher.ts`，但 FIT-AP 与通用设备保持各自后端契约。H3C FIT-AP 外部终端固定由后端按 Telnet 23 直连生成，不保存、不读取、不传递 FIT-AP 登录凭据。

FIT-AP 资源 XLSX 与 OmniPeek 名称表是独立入口：前者面向资产核对，提交当前 AC、`filtered / selected / all` 范围、AP UUID 和页面同语义筛选，不提交分页或整行数据；后端 Export Process 从只读 SQLite 生成“AP资源清单 / Radio明细 / 导出说明”。AP 主表按规范化 MAC 去重且始终一 AP 一行，Radio 单独展开；缺失字段保留空白并写入数据完整性。FIT-AP 资源使用共享用户目标协调器，在创建任务前选择 `.xlsx` 路径，取消不提交；Artifact 就绪后按大小和 SHA-256 写入预选位置，失败时保留并允许在任务中心换位置，不重新生成。OmniPeek 保留既有专用目录/文件选择和授权绑定。Browser 仅启动后端下载，不声称已验证本地落盘。两类导出过程都不得连接 AC、AP 或交换机。

FIT-AP 资源按所属 AC 查询。可搜索名称、IP、MAC 和桌面授权可见的序列号，按 AP 组、Radio 状态筛选。AP 状态、光衰状态、型号和交换机支持多选。同一字段选中值按精确匹配 OR，字段之间按 AND；后端先过滤再分页，并将同一组选值用于 `filtered` XLSX 导出与导出说明。旧版单字符串查询参数、无筛选的 `all` 和勾选 UUID 的 `selected` 导出仍兼容；批量选择不会改变 AC 范围、设备采集或刷新命令。

FIT-AP 资源、配置快照、Radio、历史和 AP 扩展表格使用 `NcDataTable`。FIT-AP 页面原有私有列显隐已由公共列设置替代；排序、筛选、光衰状态、选择和详情操作继续使用原 Store/API 语义。页面不得重新直接声明 `el-table-column` 或私有列宽算法。

AC/FIT-AP CLI 采集采用资源优先的容错语义：`display wlan ap all`、地址和 Radio 是主资源链，主资源成功后独立保存；AP Group、未认证 AP、连接记录、Radio 类型、LLDP、BBSSID 和 AC 概览属于可选组件。能力未登记为 `UNSUPPORTED`，实际命令错误或超时为 `FAILED`，两者都不能覆盖已经保存的有效资源或历史字段；最终结果使用 `SUCCESS`、`PARTIAL`、`FAILED`，并保持重复刷新幂等。

AC running/saved 快照对比通过 `configDiffAdapter.ts` 转为共享配置 Diff 模型，并复用 `apps/desktop_renderer/src/components/config-diff/ConfigDiffViewer.vue`。Renderer 不解析 Unified Diff 还原正文；完整左右文本、标签、结构化行和摘要均由 AC 后端按快照 ID 与受控局点路径返回。

AP 点表导入入口归属“轨道交通 / 基础资料”；AC 管理不显示独立“导入 AP 元数据”按钮。FIT-AP 仍可按 MAC 消费共享基础资料关联结果，但不得在 AC 页面建立第二套点表预览或写入流程。

基础资料页传入 FIT-AP 详情时使用唯一 MAC 匹配得到的 `fit_ap_id` 与 `fit_ap_ac_id`，AC 页面监听路由变化并复用现有详情抽屉；MAC 未匹配或重复匹配时不打开任意 AP。

页面卡片、状态、配置文本和原始回显统一消费 `theme/` 的面板、状态和代码语义 Token，不维护固定浅色面板或隐式深色日志主题。

表格展示改动运行本目录 Vitest、公共表格测试、`vue-tsc` 和 `scripts/ui` Guard；真实 AC/FIT-AP 数据和 Electron 多尺寸视觉仍按既有验收边界单独确认。
