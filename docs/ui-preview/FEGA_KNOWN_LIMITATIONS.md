# FEGA-01 已知限制与采用建议

建议保留 Feega 作为**可选的本地试验工具**。目前没有达到长期默认 UI 工作流的门槛。已经证明 Feega 可以直接写回设备管理真实 SFC，工具栏、表格行高和字体可以随 Vite HMR 在独立 Electron 中看到。分组面板和右侧详情的宽度应由 Codex 修改现有的布局状态与变量。

| 限制 | 实际含义 |
| --- | --- |
| 浏览器鼠标操作未闭环 | Kiteline 入口不可达。协议写回、实际 Electron 和浏览器面板鼠标验收是三种证据。 |
| 直接 attach 缺少定位标记 | 已运行的普通 Vite 模块不会因 Feega 代理加桥自动增加 SFC 标记，托管 Vite 可恢复。 |
| pnpm 编译器解析 | Feega 从其注入目录直接 require @vue/compiler-sfc。试点仅在 node_modules 暴露现有版本，无需升级产品依赖。 |
| 动态值与组件包装 | 宽度受分组 flex-basis、CSS 变量和 ContextPanel 状态控制。v-for 共享模板位置，:class、:style 的表达式编辑未验证。 |
| scoped 不是默认保证 | 单文件首次创建 style 可能为全局普通块。共享表格需要聚焦当前页面的 scoped 深选择器。 |
| 构建与 UI 验收 | 发布前继续走现有 Vite、Electron、Python 检查入口。双尺寸原生窗口和完整交互仍待验证。 |

建议的协作顺序是 Feega 选取并 Copy for agent，将文件、行号、选择器、路由、viewport 和当前状态交给 Codex。Codex 用 Git Diff 复核并维护 Vue scoped CSS 或设计 token，最后在真实 Electron 验证。已验证的组合是现有 Vite HMR、Electron、Codex 与 Git，Feega CLI 可附加到试验流程。正式产品无需加入 Feega npm 依赖、扩展、嵌入面板、云服务或 ACP。可比较 Vue DevTools 的组件定位、浏览器 CSS Inspector 的级联检查和 Histoire 的独立组件验证，三项本阶段未安装实测。
