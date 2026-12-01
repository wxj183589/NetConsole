# Phase UI-8 工作台质量验收

状态 **PARTIAL**。上下文面板收缩与展开后保持键盘焦点，长标题可换行，操作按钮保留可用宽度。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| 面板键盘与双分辨率 | PASS | 实际 Electron 设备右栏在 1920×1080 和 2560×1440 通过空格键收缩及展开，焦点留在操作按钮。截图位于 Workspace `reports/tests/ui-8`。 |
| 代表性路由 | PASS | Electron 打开设备、AC、FIT-AP、MESH、任务、地面值守、车载 MR、轨旁 AP、无线看板、设备文件、网络测试、维护共 12 个路由。测量时页面根布局无横向溢出。 |
| 构建与定向回归 | PASS | Renderer 构建及导航、标签、KeepAlive 7 项通过。Electron TypeScript 及工作区契约 16 项通过。 |
| Windows 窗口 | PARTIAL | Windows 原生窗口最大化、还原验证通过，窗口 DPI 为 96。第二块物理显示器缺失，跨屏 DPI 为 `BLOCKED_EXTERNAL_ENVIRONMENT`。 |
| 长时运行、内存和全部权限组合 | PARTIAL | 已覆盖启动和代表性路由。生产构建仍有既有 Console 高亮 CSS 和大分块提示。长时运行和全路由权限组合缺少证据。 |

开发态首次加载个别路由时 Vite 重新优化依赖并刷新页面。重试后相关路由加载成功。安装态复验仍待执行。
