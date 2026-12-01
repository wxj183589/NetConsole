# Phase UI-8 工作台质量验收

状态 **PARTIAL**。上下文面板收缩与展开后保持键盘焦点，长标题可换行，操作按钮保留可用宽度。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| 面板键盘与双分辨率 | PASS | 实际 Electron 设备右栏在 1920×1080 和 2560×1440 通过空格键收缩及展开，焦点留在操作按钮。截图位于 Workspace `reports/tests/ui-8`。 |
| 当前导航路由 | PASS | Electron 核对 33 个静态导航入口。31 个启用入口打开成功，根布局无横向溢出。2 个入口按当前功能配置隐藏。结果保存在 `electron-route-matrix.json`。 |
| 构建与回归 | PASS | 代码提交 `3a43b229` 的 Renderer 构建、TypeScript 和完整 Renderer 1,699 项通过，见 `renderer-final-3a43b229.json`。Electron Main/Preload 构建、TypeScript 和完整 Electron 343 项通过。Python runtime、Feature Registry、终端传输与档案 68 项通过。 |
| ESLint | PARTIAL | 对 9 个改动源文件以相同配置和浏览器全局变量对比 `2b8d0712`，新增诊断 0。原有 68 条诊断分布在 MESH、地面值守、设备页、客户端和维护页。逐文件结果见 `eslint-baseline.json`。 |
| Windows 窗口 | PARTIAL | Windows 原生窗口最大化、还原验证通过，窗口 DPI 为 96。第二块物理显示器缺失，跨屏 DPI 为 `BLOCKED_EXTERNAL_ENVIRONMENT`。 |
| 启动与退出 | PASS | 在独立测试根执行 `pnpm run smoke:workspace-tray`，真实 Electron 启动、托盘回收和恢复后退出。日志记录下载关闭、Backend 停止和退出返回，进程返回 0。 |
| Windows 解包制品 | PASS | 使用现有 Electron 43.1.1 运行时构建 `3a43b229` 的 Windows x64 解包目录。冻结 Backend、Renderer、健康接口和运行日志的提交一致，`PACKAGED_DIRTY=false`。独立测试根通过 packaged smoke，覆盖设备库迁移、无人值守状态、MESH 导入和退出。日志为 `package-3a43b229.log`。 |
| Windows 解包 GUI | PASS | 使用 `0ab882fd` 解包制品，在隔离演示数据根打开设备列表，核对设备右栏开关及退出码 0。双分辨率截图为 `unpacked-devices-*.png`。 |
| 长时运行、内存和全部权限组合 | PARTIAL | 3 分钟内 7 次采样，Electron 主进程 Private Bytes 为 92.9–94.2 MiB，工作集为 189.6–190.7 MiB。完整长时场景、Renderer 内存及全权限组合待验证。生产构建仍有既有 Console 高亮 CSS 和大分块提示。 |

开发态首次加载个别路由时 Vite 重新优化依赖并刷新页面。重试后相关路由加载成功。安装态复验仍待执行。

Renderer API 客户端修复定时计划取消时对空 204 响应的误报。共享契约影响按 L3 核对。204 分支沿用 HEAD 的空响应处理，原认证、取消、缓存、错误和 JSON 路径继续按原契约验证。完整 Renderer 和 Electron 套件通过，合并后须在最终目标提交复验。
