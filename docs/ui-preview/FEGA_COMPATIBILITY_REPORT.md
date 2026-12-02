# FEGA-01 NetConsole 兼容性

基线为 GitHub main `fbd89e85ff0ff0c4a48354b2d6c4417881286977`。Renderer 锁定 Vue 3.5.39、Vite 8.1.4、Vue Router 5.1.0、Element Plus 2.14.3、@vitejs/plugin-vue 6.0.7。Main 与 Preload 使用 Electron 43.1.1，主机 Node.js 24.18.0。

- Renderer 入口是 `apps/desktop_renderer/src/main.ts`，注册 Pinia、Router、平台适配器，从 `theme/{tokens,light,dark,element-plus}.css` 和 `styles/main.css` 加载全局样式。Vite 配置还包含 Element Plus 自动导入及构建元数据。设备管理是 history 路由 `/network/devices`，由 `DeviceManagementView.vue`、`DeviceGroupPanel.vue`、`ContextPanel` 与共享表格组件组成。试点样式落在已有 scoped 块。
- `apps/desktop_electron/src/main/index.ts` 管理窗口和 Python Backend 生命周期，Preload 提供白名单 Bridge。FastAPI 运行由 `src/netconsole/backend/electron_runtime.py` 接入。Browser Adapter 开发态支持既有 `VITE_API_BASE` 和 `VITE_DEV_SESSION_TOKEN`。Electron Main 管理 CSP 和 `frame-ancestors 'none'`，保持现有配置。
- A 普通浏览器预览为 **PARTIAL**。托管模式的路由 HTML 和编译模块可访问。附加模式返回桥接 HTML，但 DeviceManagementView 模块的定位标记数量为 0。托管模式最初因 pnpm 顶层不可解析 `@vue/compiler-sfc` 返回 500。仅在专项 renderer 忽略的 node_modules 内暴露已锁定的 3.5.39，并重启托管进程，主页面与分组面板编译分别得到 94、10 个标记。Kiteline CDP 不可达，浏览器鼠标选取及带认证的业务页面端到端验收未执行。
- B 真实 Electron 预览为 **PASS**。现有 `dev:codex` 在显式隔离根上启动，读取 5 条种入的演示设备，设备 API 走独立动态配置的 Backend，见[可视验收](./DEVICE_MANAGEMENT_VISUAL_ACCEPTANCE.md)。
- C 共用工作树并行运行 Feega 服务与独立 Electron 为 **PARTIAL**。本地编辑协议写入实际 SFC，Electron 实时更新并保持原路由。Feega 浏览器画面及鼠标同步未取得。
- D 将 Feega 直接嵌入产品 Electron 为 **NOT AVAILABLE**。CLI/扩展设计围绕浏览器面板和预览桥，当前 Main/Preload/CSP 架构没有该入口。
