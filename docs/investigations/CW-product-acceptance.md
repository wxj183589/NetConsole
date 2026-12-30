# CW 产品接管与 ROG 交接

开发起点 22141e3920f015685997c1872255341f0b91ac8f。复核至 340d70a30 的三项常驻探测变更只触及后端和测试，未合并到本分支。根工作区干净，其他机器未提交占用不可见。修改限 Renderer、测试、取证脚本与本报告。请 ROG 在集成候选上复跑。

## 窗口继承

证据 A 为 [V1 归档](nc-field-020-027-20261217/evidence/nc-field-020-027-real-electron-1920x1080.png) 与 [V2 Syslog](cw-syslog.png)，B 为 [V1 Heartbeat](../reports/ground-unattended-r2/evidence/r2-2/heartbeat-no-run.png) 与 [V2 Heartbeat](cw-heartbeat.png)。V2 均为上轮模拟 Renderer，B 主题不同。C 为 [设备故障修复前](cw-before.png) 和 [上轮修复后](cw-devices.png)。本轮没有新增实机截图。无图项仅列源码判断。V1 参照 3c4c23fd，详见 [初审](CW-window-ui.md)。

|V1 → V2 场景|图|布局与功能差异、处置|验收|
|---|---|---|---|
|主窗 → Product|无|默认 1280×800、最小 1024×680 已恢复，保留|PARTIAL|
|桌面标题 → 局点标题|无|Main 绑定局点，待查截断与拖动|NOT VERIFIED|
|自动隐藏菜单 → 文件和局点|无|保留切站，检查 Alt、焦点|NOT VERIFIED|
|顶部工作区 → 同区|A|沿用顶部层次，系统按钮待验|PARTIAL|
|主导航 → Product 过滤|A|左侧位置保留，业务项减少，维持|PARTIAL|
|模块栏 → ModuleSidebar|B|结构保留，改按白名单可达，窄屏待验|PARTIAL|
|多标签 → WorkspaceTabBar|A|组件沿用，末个控制台标签关闭释放，待实操|PARTIAL|
|任务状态栏 → GlobalTaskStatusBar|A|旧任务快捷项隐藏，绑定状态不代表库健康，待评估原位跳 Tasks|PARTIAL|
|页面容器 → AppRouteView|A|单工作区，原生控制台替换，保留|PARTIAL|
|滚动表格 → 库存分页|C|页脚错误数已修，真实长表待验|NOT VERIFIED|
|缩放 → 同尺寸限制|无|最大化、还原及小屏遮挡待验|NOT VERIFIED|
|字体色彩间距 → 原主题|A/B|theme 与 styles 沿用，实机字体回退待验|PARTIAL|
|弹窗抽屉右键 → 原生与内容弹窗|无|首启、导入由 Main 确认，检查取消和返回焦点|NOT VERIFIED|
|快捷键 → Product|无|检查 Tab、Esc、Alt、切页、关闭|NOT VERIFIED|
|Windows DPI → Product|无|物理像素与 DIP 分开记录|NOT VERIFIED|

## 业务接管

路由测试 R 走 createRouter、真实懒加载、导航 ID 和守卫。D 为设备页，G 为 Ground，H 为历史布局、导入适配与车辆质量，J 为 JobCenter，A 为 AC 行为，X 为请求构造对照 Python AST。R 只证明入口。未标注的分页、筛选、导出、失败、权限、真实数据与跨库一致性均待验证。路径以 apps/desktop_renderer/src/views 为起点。Rail 表示 /rail-transit，Ground 表示 Rail/ground-unattended，设备为 /network/devices。采集统一按当前 site、launch 和整数目标准入，回放按原 Task/Session，Raw 不能证明成功，Facts 与有效 Current 需分别核验。

|模块与 Product 入口|实际组件 → 能力|结果、缺口与证据|
|---|---|---|
|局点 /storage-management|SiteStoragePanel → site-profile，Main 菜单切换|只读，重启与目录待验 R|
|设备 /network/devices|DeviceManagementRouteView → DeviceManagementInventory → catalog/devices → Static|区分空、筛选、失败，标局点和写权限。详情 /devices/:deviceId、档案 /devices/archive 仍须同站整数 ID。现场查 ready、Profile、无筛选响应、实际目录和导入发布 D/X|
|组织 Rail/infrastructure、base-data|RailTransitInfrastructureView、RailBaseDataNativeWorkspace → Catalog 组织站点区间|维护已接，跨站历史待验 R|
|AC /ac-management|WirelessWorkbenchView → AcManagementView → AC 资源采集|主备与盘点，批量更新覆盖待验 A|
|FIT-AP 同工作台及 Rail/ap-design|AcManagementView、RailApNativePlacement → Static、光衰与连接事件|归属期与历史需实机核对 A/R|
|交换机与 LLDP 设备详情|V2SwitchBatchPanel、V2SwitchLldpPanel → 原生 IPC 与端口、邻居历史|原地址回放和另存待验 R|
|轨旁 AP Rail/trackside-ap-business|TracksideApBusinessView → v2FitApOptical、v2SwitchLldp|筛选与父子进度，改派后回放待验 R|
|MESH Rail/mr-log-preview|V2LocalMeshLogView → 本地分析、Tasks 封存|替代旧 mesh-analysis，文件保存待验 R/J|
|MR Rail/online-mr、online-mr-analysis|OnlineMrRealtimeEntry、NativeMrArchiveWorkspace → Mesh 周期与归档|跨源 Radio 待补 R/H|
|Syslog Ground/syslog 标签|SyslogPage → 原生监听与归档|停止封段和故障提示待实测 G|
|Quick Ping Ground 标签|QuickPingPage → 探测与任务回放|最新后端轮次绑定待联合回归 G|
|Heartbeat Ground 标签|HeartbeatPage → 心跳窗口与历史|未读取与零观测卡片待核 G|
|无人值守 Ground|GroundNativeEntry → unattended/status、计划、排空与证据|新增实际记录与最早可执行 UTC，未知不推算，保留分项和失败原因 G/X|
|任务中心 /tasks|JobCenterView → Tasks、原任务证据|已有导航，状态栏快捷入口缺失 J|
|历史 Rail/history-v2、ground-unattended-replay|RailHistoryV2View、GroundNativeHistoryPlayback → 原生回放与 imported-history|Product 登记 READ_ONLY。导入汇总经 v2ImportedQuickPingHistory 读取，旧 UUID 查询分支不可据此开放 H/X|
|车辆质量 history-v2 子页|NativeVehicleQualityHistory、NativeVehicleHistoryTimeline → 时窗历史|已有时间轴，跨源聚合与长窗待验 H|
|报表与导出 设备、历史、任务子页|DeviceManagementInventory、NativeVehicleQualityHistory、JobCenterView → 原生下载与文件保存|CSV/XLSX、Raw，取消和大文件待验 D/H/J|
|设置 /settings、/logs|SystemSettingsView、NativeMaintenanceWorkspace → Product 设置、AppInfo 与构建元数据|关于页新增 SHA、Build ID、时间和 dirty，应用版本差异提示。后端 ID 缺独立来源 R、维护集成测试|
|控制台 /console|ConsoleEntry → 原生终端会话|关闭末标签与切站释放待验 R|

辅助入口逐项决策。配置中心 ConfigCollectionEntry、文件 FileManagerEntry 的 SFTP、网络计算、流量和无线扫描已放行，R 已加载，端到端未验。设备诊断旧页依赖 deviceManagement，已有设备详情 V2DeviceDiagnosticPanel 替代。AC 扩展 acWebParity 仍调用 /api/ac-management，列入候选迁移，先核对原生 AP 元数据覆盖。本机监听依赖 /api/local-network-services，归辅助维护候选。外部工具、网络测试组件保留非 Product 工具定位待 ROG 确认。旧 MESH 正式入口退役。未发现足以直接解禁的成熟遗漏。

## V1 遗留

下表路径相对 src/netconsole，前端另列。[引用索引](CW-legacy-references.md) 是文本候选，包含测试、打包和开发脚本，动态导入与安装包仍需独立核验。没有文件获删除批准。

|路径|消费者和正式链判断|处置|
|---|---|---|
|backend/electron_runtime.py、backend/api/main.py、backend/api/router.py|旧 Electron config、Web 与 TEST；Product 使用 persistent child|保留开发隔离，Main 打包合约通过|
|services/site_storage.py、services/lightweight_site_database.py、repositories/device_repository.py|旧 Service、升级工具及测试，设备正式页走整数 Catalog|保护维护消费者，不迁旧库|
|services/job_center/task_authority_index.py|task_application_service 与旧历史索引，Product 使用 Tasks|保留历史读，待归档策略|
|tools/v2_frozen_legacy_adapter.py、v2_frozen_legacy_business_db.py、v2_legacy_shadow_bridge.py|冻结回放、对账和迁移测试|保留隔离工具|
|application/rail_transit/v2_legacy_wmesh_conversion.py、v2_legacy_wmesh_history.py|转换与历史测试，正式历史应走原生来源|保留解析知识，禁止整层迁入|
|apps/desktop_renderer/src/views/devices/DeviceManagementView.vue|兼容设备分派和测试|本轮 Product 编译排除旧懒加载，缺绑定拒绝，普通兼容模式保留|
|同源 router/routes.ts、views/rail-transit/RailHistoryV2View.vue|旧地址重定向与非 Product 分支仍在，导入汇总使用 V2 API|保留守卫，后续按业务拆分|
|scripts/maintenance/check_desktop_bootstrap.py、历史配置与测试|旧站点恢复、诊断|不运行修复操作，不删|

## 验证与交接

Renderer 300 + 30 + 161 + 1 通过。第一组出现 socket hang up 输出，断言通过。Electron persistent-catalog-switch 30、common main bundle 1 通过。Vite build --mode v2-product 通过，检查 index.html 的构建标识和无独立旧设备页 chunk。构建为开发工作树，未打包。X 需 Python 3.10+，可设置 PYTHON。后端 Build ID、跨进程版本校验需 ROG 提供现有可信运行来源。未根据 Renderer 反推。未验证真实 Windows、真实设备或生产数据。

Windows 取证使用已安装的隔离测试包、Python 与 Pillow。主屏分别设 1920×1080 和 2560×1440，各取 100% 与 125% 或 150%。禁用通知，关闭敏感窗口，使用测试资料。每组重开程序，在 PowerShell 用实际 Main PID 及新的私有输出目录执行下例。

    python scripts/maintenance/capture_product_window.py --pid 1234 --out C:\CW-evidence\1080-100

按提示操作，窗口位于主屏且完全可见。对照 PNG 与 JSON，边框阴影另记。检查默认、最小、最大化与还原，标题和菜单无截断，Tab、Alt、Esc 与右键焦点，表格滚动不带动外壳，切页不丢状态，关闭最后控制台后会话释放，切站不残留旧局点数据。每项记录构建身份、预期、实测、截图路径和 PASS/FAIL。截图脚本仅采证，PENDING 不得计通过。Cloud 只验证了 --help。
