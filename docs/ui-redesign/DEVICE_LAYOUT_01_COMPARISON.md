# DEVICE_LAYOUT_01 前后实测

使用同一台 Windows 主机、真实 Electron 43.1.1、演示局点 61 台设备、浅色主题、相同视口与对应面板状态。优化前是 `8506b8da`，优化后为此基线上的专项工作树，截图版本栏仍可能显示 `8506b8da-dirty`。数字是 CDP 内容视口内的 CSS px。截图与逐列数据位于 专项证据目录（Workspace `reports/tests/device-layout-01/`）。

| 指标 | 1920×1080 前 → 后 | 2560×1440 前 → 后 |
| --- | --- | --- |
| 设备表可用宽度，列表 | 1394 → 1568 | 2034 → 2000 |
| 设备表可用宽度，展开详情 | **1022 → 1234（+212，+20.7%）** | 1662 → 1602 |
| 默认关键列完整度，展开详情 | **2/5 → 5/5** | **4/5 → 5/5** |
| 横向溢出，列表 | 68 → 0 | 0 → 0 |
| 横向溢出，展开详情 | **440 → 0** | **372 → 0** |
| 模块导航宽度 | 232 → 56 | 232 → 232 |
| 分组栏宽度 | 200 → 200 | 200 → 232 |
| 详情栏宽度 | 360 → 320 | 360 → 384 |
| 常规工具栏高度，展开详情 | 90 → 50 | 50 → 50 |
| 常规工具栏行数，展开详情 | 2 → 1 | 1 → 1 |
| 无选择时，常规区不可用按钮 | 5 → 0 | 5 → 0 |
| 批量入口 | 常驻按钮 → 有选中项时显示独立工具栏、选中数量与清空 | 同左 |

关键列为名称、管理 IP、厂商、设备类型（旧版子类列）及连接状态。完整度按默认横向起点的截图、表宽和列宽交叉判断，扣除固定操作列遮挡。单元格长名称和长地址仍可用现有提示或详情阅读。详情打开时，1920 优化后六个有标题的列宽分别为 320、274、112、144、116、192；2560 分别为 360、274、204、276、116、192。

| 操作 | 前 → 后 |
| --- | --- |
| 查看设备详情 | 点行内详情，1 步 → 同为 1 步 |
| 选择两台并打开批量移动 | 勾选两次，点移动，共 3 步 → 同为 3 步，入口紧邻选中数量 |
| 收起分组和重新展开 | 各 1 步 → 各 1 步，新增分组搜索和分栏键盘操作 |
| 调整详情栏并恢复默认 | 无入口 → 拖动一次，Enter 或双击恢复 |
| 调出更多默认隐藏字段 | 列设置 → 同一列设置，可按需显示大类和型号 |

| 状态 | 优化前 | 优化后 |
| --- | --- | --- |
| 1920 列表 | 列表（Workspace `reports/tests/device-layout-01/before-1920x1080-list.png`） | 列表（Workspace `reports/tests/device-layout-01/after-1920x1080-list.png`） |
| 1920 详情 | 详情（Workspace `reports/tests/device-layout-01/before-1920x1080-details.png`） | 详情（Workspace `reports/tests/device-layout-01/after-1920x1080-details.png`） |
| 1920 多选 | 两台（Workspace `reports/tests/device-layout-01/before-1920x1080-batch.png`） | 两台（Workspace `reports/tests/device-layout-01/after-1920x1080-batch.png`） |
| 2560 列表 | 列表（Workspace `reports/tests/device-layout-01/before-2560x1440-list.png`） | 列表（Workspace `reports/tests/device-layout-01/after-2560x1440-list.png`） |
| 2560 详情 | 详情（Workspace `reports/tests/device-layout-01/before-2560x1440-details.png`） | 详情（Workspace `reports/tests/device-layout-01/after-2560x1440-details.png`） |
| 2560 多选 | 两台（Workspace `reports/tests/device-layout-01/before-2560x1440-batch.png`） | 两台（Workspace `reports/tests/device-layout-01/after-2560x1440-batch.png`） |
