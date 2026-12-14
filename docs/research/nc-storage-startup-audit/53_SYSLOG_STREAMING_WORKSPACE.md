# D1.2 Syslog 流式工作区

## 实现

新增独立路由 `/rail-transit/syslog` 和 `SyslogWorkspaceView.vue`。路由壳只负责提供既有 Ground context、页面标题和错误提示，实际业务仍由 `SyslogPage.vue`、`GroundSyslogDetail.vue` 和原有 API 完成。

公共交互：

- `V2QueryToolbar`：设备、IP、MR、事件、时间范围、结构化筛选、查询和自动刷新。
- `V2StatusStrip`：接收登记、活动文件、解析失败、缺失、WMESH 和数据状态。
- `V2VirtualDataList`：表格/流式列表切换；窗口只渲染可视行，列表高度和行缓冲有界。
- `ContextPanel`：原始记录详情、解析字段、设备时间/接收时间、Raw 文件和行号引用。

“暂停跟随”和“停止接收”仍是两个概念；本轮没有新增虚假订阅，也没有改变旧的 auto-refresh/Backend 接收逻辑。

## Electron 结果

真实 Electron 路由验证：

- `10-syslog-independent-1600x900.png`：独立路由、公共 Header/Toolbar/StatusStrip、原始记录表格。
- `11-syslog-independent-stream-1600x900.png`：切换“流式列表”后 `V2VirtualDataList` 生效。
- 流式列表 DOM 宽度 1520px，页面横向溢出 0，当前隔离运行时记录数为 0。

## 未验证

当前 Electron 隔离运行时没有真实 Syslog 连续流和大数据量，故连续追加、自动跟随、向上翻阅时不打乱阅读位置、每秒接收量和长列表内存仍为 NOT VERIFIED。不能把当前空列表截图报告为真实流式 PASS。
