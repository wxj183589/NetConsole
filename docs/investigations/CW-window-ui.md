# 窗口继承与业务页面审查

基线 nc-v2 5843d1aabcb07ca49e10b04834ff8904c65ebb9b，参照 nc-v1 3c4c23fd2681a2058f00d69318fce51364ea2234。承接同目录 NC_V2_UI_COMPLETENESS_AUDIT_20261230 和 NC_V1_RETIREMENT_AUDIT_20261230。新增 D 线提交涉及无人值守和 Mesh 周期后端，未改桌面入口。

## 截图对照与证据限制

|V1 存档|V2 当前 Renderer|
|---|---|
|[Electron 全窗与 Syslog](nc-field-020-027-20261217/evidence/nc-field-020-027-real-electron-1920x1080.png)|[Syslog 全窗内容](cw-syslog.png)|
|[Heartbeat 无运行](../reports/ground-unattended-r2/evidence/r2-2/heartbeat-no-run.png)|[Heartbeat 读取失败](cw-heartbeat.png)|
|[V2 设备修复前](cw-before.png)|[相同请求修复后](cw-devices.png)|

左侧前两张来自 V1 分支历史记录，未证实为分支末次构建。右侧为 Linux Chromium 1920×1080，Vite 加载 Product 查询参数，模拟 Electron bridge、ready、site-profile，局点 41，其他 API 返回 503。未运行 Windows Electron。首组可看深色框架和信息密度，第二组主题、年代与数据不同，不能推断色差回归。没有 V1 设备同场景截图。原生标题、菜单和 DPI 仍需 Windows 同机复核。

## A 层规范与 P0 对照

|区域|V1 → V2 与处理|
|---|---|
|窗口与标题|main-window-startup.ts、index.ts 默认 1280×800，最小 1024×680。persistent-catalog-entry.ts 原为 1120×760，窄屏工作区缩小。本轮恢复 Product 尺寸，保留局点标题与独立 Catalog 原尺寸。小屏及缩放待验。|
|顶部菜单|V1 正式窗口自动隐藏菜单，V2 文件和局点承担导入与切站。保留可发现入口，隐藏前须验证键盘及鼠标路径。|
|主导航|沿用左侧 GlobalNavigationRail，Product 过滤可用项。保持顺序与宽度。|
|模块栏|ModuleSidebar 保留位置，改用 Product 放行结果。不可为补齐旧项绕过守卫。|
|标签页|WorkspaceTabBar 延续，AppRouteView 在最后一个控制台标签关闭时释放连接。保留切页存活行为。|
|工具栏|两版延续顶部工作区操作区，采集操作留在内容区。窗口按钮命中区待实机核对。|
|状态栏|GlobalTaskStatusBar 隐去旧 GlobalTaskCenter，数据库检查改为绑定提示。任务快捷访问减少，建议原位链接 V2 Tasks。绑定不表示四库健康。|
|容器|AppLayout 与 AppRouteView 保留单工作区。沿用原间距和滚动边界，避免嵌套整页滚动。|
|视觉|theme、styles 目录跨分支无差异。沿用亮暗变量、字体、图标尺寸和选中态，字体回退待实机核验。|
|弹窗|沿用内容区表单弹窗，V2 首启和导入由 Main 原生确认。保留焦点返回和取消路径，待验 Esc 与高 DPI。|

## B 层规范及业务清单

沿用全局主题。卡片标题标明对象与时间，表格筛选与分页同域，表单保留失败草稿。状态用文字加颜色，监控注明最后成功时间。时间轴与图表共用时区和区间，缺样断开。任务列表按 Task/Session 打开详情与原始证据。空、加载、失败、未知分开。弹窗说明范围，导出区分取消、生成、保存成功。

以下沿用前轮调用链和 V2-Takeover-Gaps 验收记录，除截图页外均未在本轮逐页操作。待验项不计为已缺失功能。

|模块|现有能力与下一步|
|---|---|
|局点|Main 首启创建、导入、切换，Renderer 只读。核验重启恢复与目录隔离。|
|设备|Integer Catalog 写入受 ready 限制。503 也曾显示 0，本轮修正。现场需比对 launch、Profile、实际目录、无筛选 inventory 与 Static 发布记录，再判断真空或权限问题。|
|组织|原生站点、组织移动与区间维护，补跨站归属期提示。|
|AC|无线工作台原生资源与主备，扩展页未放行，先确认产品范围。|
|FIT-AP|登记、光衰、归属期回放，突出改派前后 AC。|
|交换机及 LLDP|设备面板与 Ground 共用采集，详情并列端口、邻居和原地址。|
|轨旁 AP|父批、子任务和位置，区分局部阻塞与全局排空。|
|MESH|离线日志和在线链路分开，显式区分封存与分析完成。|
|MR|Radio 已有周期和归档，冷启续跑待验。|
|Syslog|沿用深色工作区，失败时保留来源和错误，避免多层红条挤压事件表。|
|Quick Ping|原探针回放，非本机超时后改址 409 交业务线。|
|Heartbeat|未读取时仍有数字卡片，需核对零值与无观测的区别。|
|无人值守|见下节。|
|任务中心|原生计划与证据回放，补状态栏直达和失败定位。|
|历史|原任务回放，统一筛选时窗与分页，检查切站清空。|
|车辆质量|已有时间轴和时窗报表，Radio 跨源聚合待补。|
|报表导出|已有 XLSX、JSON 和 Raw 保存，原生保存和取消待验。|
|设置|保留现有层级，逐项核验配置持久性。|
|控制台|ConsoleEntry 原生分派，核验最后标签关闭后的资源释放。|

## P1 无人值守

GroundNativeEntry 已显示 last_results 和资源、停止、回放入口。period_seconds 是计划间隔，本轮明确标注。后端新增 next_eligible_time_ns，Renderer 尚未消费。下一步在计划旁单列最早可执行时间，缺值显示未知，不自行推算启动时刻。

首行展示局点、运行态、刷新时间和全局排空，第二层按来源列计划、单次或周期、轮次、当前设备与进度。详情展示任务和 Raw、History。停止请求已受理仍需等待终态，单任务取消与全局停止分开。PARTIAL 保留分项，RAW_ONLY 只说明原始数据存在，FAILED 保留原因，未知不得推断离线或成功。恢复须由后端确认，资源占用不能代替任务准入。复用既有生命周期。

## 退役、协作与验证

- 正式设备和 Ground 仍走 V2 child、Integer Static、Tasks、Raw 与 History。新增周期代码未见旧服务、旧采集引擎或 UUID 后端接入。未验证全部动态依赖和无 V1 安装的冷启动。
- 历史参考包括 nc-v1 窗口参数、截图、协议。离线转换包括 frozen adapter 与 legacy WMESH。开发和测试仍可使用 electron_runtime、旧 API、旧站点库及任务索引。尚无已证明零消费者的删除候选。未触碰历史资产。
- 可见根工作区只有一个。近 60 次提交可见 A 任务、B/C 轨旁、D 周期、E Mesh、F Syslog，Main 文件有历史改动。远端 Worker 未提交占用不可见。使用独立 worktree，未改公共调度、Owner 或采集引擎。
- Vitest 定向 AppLayout Product、registry、GroundUnattendedEntry Product、DeviceManagementInventory 共 271 通过。日志出现 socket hang up，未导致用例失败。Chromium 同一 503 前后由当前 0 台变为数量未知。未完成 Windows、真实设备、现场数据、全量后端回归。P2 优先历史、车辆与报表，P3 设置和辅助工具。
