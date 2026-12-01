# RC-1 验收矩阵

| 专项 | 状态 | 证据或尚需验证的范围 |
| --- | --- | --- |
| 冻结与集成 | PASS | 基线 `15cd9679`。独立分支与工作树。Workspace 目录检查通过。 |
| 设备台账及删除保护 | PASS | 延用 UI-2 真实 Electron 证据。RC-1 定向回归复核服务端拒绝与终端 API。 |
| SSH/Telnet 控制台 | PARTIAL | UI-2 已有回环认证和连通、输入及连接关闭证据。双向输出、切换设备、断开重连及资源释放组合仍待 RC-1 实测。 |
| 批量操作 | PARTIAL | UI-2 已校验两个 UUID 和部分成功/失败，RC-1 原生组合待验证。 |
| CSV 文件流程 | PARTIAL | UI-2 已有原生导出、哈希一致及预览冲突证据。原生文件选择到确认、重复冲突与保存的组合待测。 |
| 台账 DPAPI | DEFERRED_BY_PRODUCT_CONTRACT | 现行数据库与完整局点包契约允许可移植设备凭据。终端 Profile 与 Jump 凭据有独立 DPAPI 契约。详见问题清单。 |
| Excel 工作簿设备导入 | NOT_IMPLEMENTED | 原生台账导入只支持 CSV。已提供的 Excel 导出属于独立契约。 |
| AC/FIT-AP 组名 | PARTIAL | 现有真实采集存档的 API 回归通过。尚需原生 Electron、非空 AP 组虚拟设备实时采集和对象切换。 |
| 现场无线联动 | BLOCKED_EXTERNAL_ENVIRONMENT | 缺少经过授权且具备完整 AP/WLAN/MESH 样本的现场证据。 |
| 百万行结构化仓储 | PASS | 一百万条记录、单个 source ID。主图返回 8,000 条记录和 99 个事件，未向 Renderer 送入百万条记录。 |
| MESH 原始日志性能全链路 | PARTIAL | 仓储专项已测，原始解析、分段滑动、取消、交互百分位与端到端内存仍待验证。 |
| 五类采集的安全审计 | PARTIAL | 继承真实 Worker 证据，普通任务日志和审计人身份需要分开验收。 |
| 通用配置下发及回滚 | NOT_IMPLEMENTED | 仅有配置采集及待审阅配置生成。 |
| 地面无人值守 | PARTIAL | 八小时组件试验已启动。需补真实设备、位置/AP 切换、状态恢复及 Electron 联动。 |
| 其他启用页面 | PARTIAL | UI-8 已验证 31 个启用入口。MR 回放、文件传输、无线看板、版本更新、维护等核心操作仍需按原生环境验收。 |
| 解包制品 | PASS | 延用 `3a43b229` 的 Windows x64 smoke 和制品来源证明。 |
| 正式 Windows 安装、升级、卸载 | BLOCKED_EXTERNAL_ENVIRONMENT | 当前尚无独立可用的 Windows Guest/快照和旧版升级基线。当前宿主用户数据不用于此类测试。 |
| 跨物理显示器 DPI | BLOCKED_EXTERNAL_ENVIRONMENT | Windows 仅枚举到一台可用显示器。最大化及还原沿用 UI-8 原生证据。 |
| 八小时稳定性 | PARTIAL | 解包制品与合成地面组件测试运行中。综合 MESH、后台采集、权限组合、WS 和异常重启待验证。 |
