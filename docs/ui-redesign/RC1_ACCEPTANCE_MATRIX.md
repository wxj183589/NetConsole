# RC-1 验收矩阵

| 专项 | 状态 | 证据或尚需验证的范围 |
| --- | --- | --- |
| 冻结与集成 | PASS | 基线 `15cd9679`。独立分支与工作树。Workspace 目录检查通过。 |
| 设备台账及删除保护 | PASS | 延用 UI-2 真实 Electron 证据。RC-1 定向回归复核服务端拒绝与终端 API。 |
| SSH/Telnet 控制台 | PASS | Windows Electron 解包版连接两台隔离回环虚拟设备，双协议收发、对端断开后自动重连及终端标签关闭后的连接释放通过。切换两设备标签成功。 |
| 批量操作 | PARTIAL | RC-1 Electron 选择两台回环测试资产，批量移动成功 2、失败 0，API 读回两个 UUID 和同一分组。同一入口提交双设备健康检查，观察到两台运行中；夹具终态统计未取证。其余组合沿用 UI-2 API 证据。 |
| CSV 文件流程 | PARTIAL | RC-1 Electron 预览两条冲突并禁用确认，替换为合规 CSV 后核对 SHA-256、确认和读回。测试通过 Chromium 文件输入，原生文件选择器未验证；导出与原生保存沿用 UI-2 证据。 |
| 台账 DPAPI | DEFERRED_BY_PRODUCT_CONTRACT | 现行数据库与完整局点包契约允许可移植设备凭据。终端 Profile 与 Jump 凭据有独立 DPAPI 契约。详见问题清单。 |
| Excel 工作簿设备导入 | NOT_IMPLEMENTED | 原生台账导入只支持 CSV。已提供的 Excel 导出属于独立契约。 |
| AC/FIT-AP 组名 | PARTIAL | 现有真实采集存档的 API 回归通过。Electron 演示局点切换两个 AP 并显示各自序列号。非空组名尚需虚拟 AC 实时采集和右栏联验。 |
| 现场无线联动 | BLOCKED_EXTERNAL_ENVIRONMENT | 缺少经过授权且具备完整 AP/WLAN/MESH 样本的现场证据。 |
| 百万行结构化仓储 | PASS | 一百万条记录、单个 source ID。主图返回 8,000 条记录和 99 个事件，未向 Renderer 送入百万条记录。 |
| MESH 原始日志性能全链路 | PARTIAL | 仓储分页、时间窗及合成原始日志解析通过，Parser 取消与百万行 XLSX 校验通过。宽窗口中间结果达 836 MB。消除重复复制后同场景峰值下降至 2,193 MiB，仍有发布风险。Electron 图表交互、UI 取消和端到端内存仍待验证。 |
| 五类采集运行追溯 | PARTIAL | 继承 UI-5 的虚拟设备 Worker 成功与逐设备结果证据。配置和光衰覆盖失败反馈，剩余任务类型的失败追溯待核对。 |
| 通用配置下发及回滚 | NOT_IMPLEMENTED | 仅有配置采集及待审阅配置生成。 |
| 地面无人值守 | PARTIAL | 八小时组件试验已启动。需补真实设备、位置/AP 切换、状态恢复及 Electron 联动。 |
| 其他启用页面 | PARTIAL | UI-8 已验证 31 个启用入口。MR 回放、文件传输、无线看板、版本更新、维护等核心操作仍需按原生环境验收。 |
| 解包制品 | PASS | 延用 `3a43b229` 的 Windows x64 smoke 和制品来源证明。 |
| 正式 Windows 安装、升级、卸载 | BLOCKED_EXTERNAL_ENVIRONMENT | 旧版 Full Installer SHA-256 与发布清单一致。未发现独立可用的 Windows Guest/快照，未使用宿主用户数据进行安装验收。 |
| 跨物理显示器 DPI | BLOCKED_EXTERNAL_ENVIRONMENT | Windows 仅枚举到一台可用显示器。最大化及还原沿用 UI-8 原生证据。 |
| 八小时稳定性 | PARTIAL | 解包制品与合成地面组件独立复跑，完整时长和终态待取证。 |


## RC-1.1 复核

| 专项 | 状态 | 当前证据 |
| --- | --- | --- |
| MESH 宽窗口 | PARTIAL | 单源语义哈希一致，Python 峰值 1,999.047 MiB。显式 Peer 时间窗的 HTTP 断开信号与读取取消通过定向测试。真实 Electron 取消时延、全链路延迟分位和资源上限待验。 |
| HCL 非空组名 | PARTIAL | 实时只读采集、原始日志、隔离库、正式 API、Electron 右栏已印证一台 AP。双 AP 与组织关联待验。 |
| 人员账号与认证 | OUT OF SCOPE | 2026-12-01 产品决定。现有桌面会话继续承担应用访问控制。 |
| 原八小时试验 | FAIL | 两项日志最后采样约 50 分钟。原进程均退出，缺完成终态。 |
| RC-1.1 Windows 候选制品 | PASS | 冻结候选 `2b8ef0b0` x64 NSIS 生成，制品清单、哈希、版本一致性和 packaged smoke 均通过。 |
| Authenticode | PARTIAL | Windows 返回 `NotSigned`，制品签名待补。 |
| RC-1.1 打包 Electron MESH | PARTIAL | 同源 50,000 行经正式界面导入、匹配 MR 并显示 RSSI 图。完整百万行原始文件 148,188,890 B，预览返回 `SOURCE_SIZE_EXCEEDED`。 |
| 源码 Electron 百万行 RSSI | PARTIAL | 已归档单源读取及绘图成功，100,000 个采样时刻。完整交互延迟分位及三进程峰值待验。 |
| Electron 原始采样取消 | PASS | 源码与冻结候选 `e141ea24` 在独立合成根分别复验。切离 AP 历史页签触发 `net::ERR_ABORTED`，重新进入取得 HTTP 200 并显示两条采样。 |
| MESH 导出取消 | PARTIAL | 正式原始链路导出 Worker 在第一行数据写入后被取消，退出码 2，临时工作簿已清理，未发布产物。Electron 取消入口待验。 |
| 原生 CSV 导入导出 | PASS | Windows 打开和另存为对话框均经实际操作。预览正确拦截 2 条冲突，合规记录落库后导出 1 行，磁盘文件与服务端产物 SHA-256 一致。 |
| 双设备批量连接与刷新 | PASS | 打包 Electron 的连接批次到达 2/2。源码 `6a63c055` 与解包候选 `2b8ef0b0` 均复验刷新部分成功 1、失败 1，双视口的汇总和逐设备显示与 API 一致。 |
| 双设备批量编辑 | PASS | 打包 Electron 经原生打开对话框导入两行更新，按主 IP 匹配，两台预检通过并按原 UUID 读回变更。 |
| 健康检查终态显示 | PASS | 冻结候选 `68adb89f` 的原生 Electron 复验完成 2/2，连接成功的测试设备显示健康检查“失败”，与汇总一致。52 项设备页测试和 Vue 类型检查通过。 |
| Windows 解包长稳复跑 | FAIL | 两个隔离实例在约 4 小时 31 分和 4 小时 27 分时提前退出。Electron 记录托盘退出，进程退出码均为 0。 |
| Ground 合成组件长稳复跑 | PARTIAL | 17:22 启动，继续采样，八小时终态待取证。 |
| Windows 安装 | BLOCKED_EXTERNAL_ENVIRONMENT | 已创建断网 Windows 10 测试克隆，VMware Authorization Service 停止且当前会话无法启动。 |
