# CW 正式业务接管增量交接

开发从 340d70a30 开始，同步至 a31eae4b2，上一轮六项成果由 ROG 合入。对照 [19 模块基线](CW-product-acceptance.md)。未改全局外壳、Guard 放行规则、后端或数据库。表内“沿用”只继承上轮结论，不能视作新现场证据。

## 业务范围

|模块|Product 入口和本轮结果|待核实|
|---|---|---|
|局点|局点菜单、storage-management 沿用，新增查询与写操作核对 site 和 launch|实机重启切站|
|设备|devices/archive 的 DeviceArchiveNativeWorkspace 禁止未应用搜索词时 CSV/XLSX 按旧范围导出，读失败不显示 0|现场 Static 数据与授权|
|组织基础资料|rail-transit/base-data 沿用，档案导出继续使用组织和类型过滤|跨站变更|
|AC|ac-management 沿用，执行历史读取 AC 资源批次|真实 AC 批量与接入事件|
|FIT-AP|设备详情 DeviceInventoryFacts 使用光衰 after 游标回查上一页，换址重置，失败不前移|无线工作台自身分页另验|
|交换机与 LLDP|设备详情 V2SwitchLldpPanel 支持按当前地址回查上一页，保留现有端口与历史读取|设备数据变动后的游标失效|
|轨旁 AP|任务中心 TracksideParentProgress 查询精确父任务，校验来源计数与总数，区分仅 Raw、失败和排空未确认|实机批量采集与冷启动|
|MESH|mr-log-preview 沿用，新增 AC/MR Mesh-Link 执行来源|离线文件保存|
|MR|online-mr 和 online-mr-analysis 沿用，任务中心按原激活序号展示轮次|Radio 跨源质量聚合|
|Syslog|Ground 核对保存监听配置与 revision 后才能恢复含 Syslog 的方案|真实监听和端口占用|
|Quick Ping|Ground 与任务中心执行历史读取原任务及会话|现场换址及历史覆盖率|
|Heartbeat|原生入口沿用，执行历史显示轮次和未确认原因|真实窗口统计|
|无人值守|GroundResidentActions 用已有 plan GET、POST pause/resume、DELETE，按能力及 action_token 二次确认。暂停排空不算已暂停|Windows 真实停止重启和并发写竞争|
|任务中心|tasks 保留原任务列表，新增父批与驻留历史。上次停机证明缺失且有待确认父任务时可查摘要，不授予停止或 Raw 权限|现场只读模式|
|历史|history-v2 的 READ_ONLY 边界保留。任务中心补计划代次、原轮次、来源、失败和 History 证据，缺索引独立提示|非索引来源需要 ROG 后端核证|
|车辆质量|NativeVehicleQualityHistory 切站取消旧请求，拒绝错序和错误游标|长时窗性能|
|报表|车辆 XLSX 历史按后端 20 条倒序分页，支持返回较新记录，失败保留上一页|Windows 另存对话框|
|设置|settings 原生光衰配置及 logs 关于页沿用|Backend ID 独立来源|
|控制台|console 原生会话沿用|关闭末标签释放连接|

辅助工具继续沿用前轮分类。未开放旧 AC 扩展、本机监听或旧设备诊断路由。设备诊断继续使用库存详情面板。

## 关键验收步骤

1. 设备档案输入新词，确认两种导出均禁用。提交后核对导出请求的组织、类型、搜索词和当前局点。光衰、LLDP 分别走三页后回退，换地址后确认不能沿用旧游标。
2. 隔离测试局点打开地面无人值守，点击核对驻留计划，检查代次、目标与监听配置。用测试方案核对暂停排空、暂停完成、恢复及拒绝陈旧令牌。只对可丢弃的测试方案核对删除确认。禁止使用真实生产方案验收删除。
3. 任务中心输入轨旁父任务编号，按 Tasks 快照校验 finished、observed、raw_only 和 drain_unconfirmed。拒绝跨站与分项合计不一致响应。父任务没有子会话身份，不调用旧版要求 session_id 的单任务解码器。
4. 驻留历史查询全部或单个代次，核对 v2_product_resident_plan_execution_routes.py 安装的 executions 路由、激活序号和 Task/Session。空记录不能替代未索引提示，Raw 回执不证明成功。再按车辆报告记录正反向翻页。

## 隔离和自动化

合并候选在 Linux 上运行 11 个 Vitest 文件，499 项通过。部分夹具记录 localhost:3000 连接拒绝和连接重置。vue-tsc -b 使用 6000 MiB Node 堆上限通过。vite build --mode v2-product 通过，产物含 GroundNativeEntry 和 JobCenterView，未见两项旧 Ground 独立页面块。未执行 Python 后端测试、Windows Electron、安装包或真实设备验收。

Product 编译不引入 GroundExecutionModes、GroundUnattendedView 这两个旧分派，保留非 Product 分支及测试。DeviceInventoryFacts 中 collectSwitch、readCollectionAvailability 没有模板或函数调用，旧函数误接光衰刷新，已移除。真实交换机操作仍由 V2SwitchLldpPanel 承接。独立 V2FitApOpticalPanel 仍有测试消费者，未删除。保留协议和全部历史资产。

Ground 集成测试读取正式导航、路由记录、真实 Guard 及实际组件，对照请求方法、scope、代次令牌及 202。JobCenter 测试覆盖父任务计数、精确整数身份、跨局点拒绝、执行历史及游标。车辆测试覆盖前后页、坏游标与已核验结果保留。HTTP 测试使用受控响应，未启动真实受管后端。需 ROG 在 Windows 集成候选复跑 resident_switch、resident_plan_execution_history、trackside_optical_parent_route 及本报告实机步骤。
