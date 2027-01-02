# 轨道交通页面

本目录承载轨旁 AP、车载 MR、Mesh 分析、基础资料、通信监控和综合看板页面。在线采集与离线分析由 Python Service/Job/导出进程提供。

各页面通过对应 API、Store 和 ViewModel 展示查询或受控操作；修改领域字段、图表或导入流程时运行本目录定向测试并同步专题文档。

`VehicleMrOnlineView.vue` 是列车 Mesh-Link 在线状态的唯一用户入口。页面每列车一行展示 CT/TC 两端，通信详情抽屉展示 MR、当前 AP、MAC、Radio、RSSI、位置、匹配状态、两侧收光和历史；所有状态与匹配结论来自 Python Query Service。旧 `/ac-management/mesh-links` 只做兼容重定向，底层 AC Mesh-Link API 保留为 deprecated 契约。

列车在线站点由 Query Service 按端别独立解析：当前 Mesh-Link 提供的有效站点优先；当前站点缺失时，仅在当前 AP 与同一局点、同一列车、同一端的历史 AP 名称经去空白和大小写规范化后完整一致且无身份警告时回退历史站点。AP 切换、缺失、歧义或未知站点均保持未知，不通过 AP 编号、相邻站顺序或列车方向推断站点。RSSI 继续按 main 现有契约显示数值，不追加 `dBm`。

`RailTransitBaseDataView.vue` 是基础资料唯一入口。无 query 的 `/rail-transit/base-data` 永远进入“基础资料总览”查看态；重新进入、根路由刷新或切换局点也回到总览，显式 `?tab=trackside-ap` 等 deep-link 才进入指定子页。总览、站点与区间、轨旁 AP、轨旁 AP 规划、列车与车载 MR 都先显示已保存数据，用户点击本子页“解锁当前子页”后才建立该 scope 的 revision 草稿并编辑；保存或放弃只影响当前 scope，绝不提供全局解锁或全局保存。数据质量、导入预览、导入审计和关联运行状态保持只读。站点来源预览由后端只读读取设备管理“车站”分组的 `station` 字段，确定性移除 1～3 位辅助顺序前缀，并按规范站名与节点类型匹配既有资料；页面只把选中候选或四工作表 XLSX 模板预览应用到“站点与区间”草稿，覆盖匹配项时保留既有节点身份、引用和人工字段。AP 点表只应用到“轨旁 AP”草稿，`ap_switch_port_point_table` 允许缺少里程并跳过 MAC 为 `-` 的空端口行；AC 管理不得恢复独立导入入口。区间生成只向后端提交当前站点/区间草稿并展示双向与端点预览，人工区间、冲突项和默认保留的过期自动区间不得在前端被静默覆盖或删除。轨旁 AP 规划只能匹配已有正式 `station_id`，使用逐站编辑表和只读上线情况概览；规划 AP 总数量由用户维护，实际上线按稳定 `station_id` 汇总当前项目有效 FIT-AP，参考资料记录数不得作为上线率分母或覆盖规划值。旧 VLAN 分组 API 与表只作兼容，不得恢复分组页面。旧独立规划路由只做兼容重定向，不得恢复重复页面或导航。

轨旁 AP 表格将 AC 当前真实名称与项目点位编号分开显示：名称来自运行态 `fit_ap_name`，点位编号来自基础资料 `point_code`。FIT-AP 按规范化 MAC 唯一关联；基础资料提供“导出重命名命令”，仅通过任务中心生成受控 TXT Artifact，不执行设备命令，并支持未保存草稿的明确选择。

基础资料、Online MR、Mesh 原始回显和通信日志均消费共享面板、状态和代码 Token；图表配色只从 `theme/echarts.ts` 读取。轨旁 AP 业务页首次加载才使用整表遮罩，后续刷新保留上一次成功数据；接口简称和光衰中文展示只是 presentation，导出通过 Task/Artifact 和 Runtime Adapter 保存。

`OnlineMrAnalysisView.vue` 始终先读取会话 metadata，再按 `database_summary.status` 局部加载 parsed 数据；缺库、旧库和不可读库不能阻止原始日志或采集日志展示。页面状态和已加载数据按局点与 `session_id` 隔离，切换会话时立即切换到目标缓存，并通过请求 generation/AbortController 丢弃迟到响应；A -> B -> A 可以恢复 A，不能把 B 的表格或视口带回 A。应用级 `KeepAlive` 返回同一分析上下文时保留会话、活动 Tab、已加载表格、统一时间视口、锁定时刻、关联指标和双图布局，不重复拉取完整详情；停用期间关闭图表 active 状态。动态图从 `OnlineMrQueryService` 的统一 Timeline 指标读取 ACTIVE 主链、ACTIVE/STANDBY 轨旁 AP、Channel Busy、fping、iPerf 和接口速率，不从 `main_link` 表格分页结果拼曲线；`OnlineMrRssiChart` 适配后复用离线 MESH 的 `MeshRssiChart`、`MeshTracksideSignalChart` 与公共 `RailRssiComparison`。fping/iPerf 在查询时通过同一 `SessionTimeAlignment` 映射到 MR 设备时间，保留原始采集时间，低置信度显式降级。Online MR 与离线 MESH 的解析/重建均进入 Job Center，不在 Renderer 或 FastAPI 请求线程同步运行。

正式 V2 的「MR 原始 MESH 日志预览」通过 `V2LocalMeshLogView.vue` 提供单文件预览、完整分析及报告另存。旧 `/rail-transit/mesh-analysis` 地址进入“功能暂不可用”页，正式构建不再包含旧 MESH v1 回放面板或 `/legacy-v1` API。在线 MR 图表与历史查询继续使用各自引用的共享模块，并通过 V2 整数身份、Tasks、Raw、Facts 和 History 链路读取。

`MeshAnalysisView.vue` 按会话和指标区隔离旧 schema；单个损坏派生库不能拖垮概览。普通导入固定为“显式准备当前局点正式车载 MR → 统一预览 ZIP/LOG/GZ/文件夹 → 自动匹配 CT/CW → 确认导入并分析 → Task 完成后自动打开新来源”，无法匹配时才展开高级内部归属。当前来源重建使用 `mesh_source_rebuild`，raw 缺失但 bundle 可恢复时显示恢复动作；局点级 schema 不兼容由 `mesh_derived_data_repair` 自动维护并在完成后继续等待导入，不要求退出软件或执行脚本。重建任务完成后，页面只失效受影响会话的详情缓存：活动页面立即重新读取当前详情和活动标签，停用页面在重新激活时消费待刷新状态；顶部“刷新结果”同时刷新概览与当前会话，并保留标签、筛选和分页。页面不得删除 SQLite 或绕过确认。
