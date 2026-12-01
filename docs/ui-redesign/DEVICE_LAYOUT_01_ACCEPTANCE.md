# DEVICE_LAYOUT_01 验收

2026-12-02 · **PARTIAL**。基于 RC-1 `8506b8da` 的独立专项，真实 Electron 43.1.1 使用隔离演示局点。布局对比使用同一份 61 台数据、浅色主题，视口 1920×1080 和 2560×1440。终端测试在对比之后另加两台回环设备。

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 双分辨率列表、详情和双选 | PASS | [前后对比](DEVICE_LAYOUT_01_COMPARISON.md)，每种视口各有三张前后截图 |
| 分组收缩、展开、搜索和键盘重置 | PASS | [收缩截图](../../../../reports/tests/device-layout-01/after-1920-group-collapsed.png)，[Electron 操作结果](../../../../reports/tests/device-layout-01/workflow.json) |
| 详情拖动、边界、折叠、关闭焦点和恢复 | PASS | [拖动截图](../../../../reports/tests/device-layout-01/after-1920-detail-resized.png)，指针从 320 调到 360，键盘验证 300/440 边界与默认值 |
| 分页、切换标签、搜索和空结果 | PASS | [多标签截图](../../../../reports/tests/device-layout-01/after-1920-tabs.png)，页码恢复，搜索得到 1 条和 0 条 |
| 单选、双选和批量分组提交 | PASS | [批量回读](../../../../reports/tests/device-layout-01/batch-write.json)，提示成功 2、失败 0，两台对象都回读到指定分组 |
| CSV 导入预检 | PASS | [预检截图](../../../../reports/tests/device-layout-01/after-1920-csv-preview.png)，重复主地址使提交禁用。文件通过 CDP 注入 |
| CSV 导出 | PARTIAL | [导出范围](../../../../reports/tests/device-layout-01/after-1920-export-scope.png)，界面确认默认为已选；[真实 Worker](../../../../reports/tests/device-layout-01/csv-export-worker.json) 生成 2 行无凭据文件，有 SHA-256。原生保存对话框端到端未验证 |
| SSH/Telnet 和工作标签 | PASS | [回环终端数据](../../../../reports/tests/device-layout-01/terminal/terminal-evidence.json) · [多标签截图](../../../../reports/tests/device-layout-01/terminal/terminal-multitab-1920.png)，两个协议收到命令，关闭详情和切换标签后同一会话仍运行 |
| Renderer、Python、TypeScript、ESLint、构建 | PASS | Renderer 87 项，Python 150 项（17 条警告），Vue TypeScript 和四个修改文件 ESLint 通过，Renderer 生产构建通过（分块大小提示） |
| 深色主题、完整权限与连接状态组合 | NOT VERIFIED | 本轮截图和实测数据以浅色和隔离演示配置为准 |

测试根为 Workspace `test-data/NetConsole/device-layout-01`。生产和原始开发数据写入均为 0，无数据库删除。RC-1 在并行任务中推进，独立专项保留已测基线。
