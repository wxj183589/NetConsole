# FEGA-01 Feega 源码研究

2026-12-03。npm latest 为 `feega@0.5.1`，发布时间为 2026-12-01 20:06:16 UTC。npm 要求 Node.js ≥20，Windows 11 实测 Node.js 24.18.0、npm 11.16.0。使用 [npm 元数据](https://registry.npmjs.org/feega/0.5.1) 指向的包，源码通过 GitHub 下载到 Workspace 研究目录，审计快照为 `912b82b934e8d7a4a8366e5c46fc5666ad45f481`。npm 元数据无 gitHead，源码快照与包分别保留，不推断二者完全同版。该快照的 [LICENSE](https://github.com/andreabuttarelli/feega/blob/912b82b934e8d7a4a8366e5c46fc5666ad45f481/LICENSE) 正文为 Apache License 2.0，npm 包元数据同为 Apache-2.0。

| 机制 | 实现与本轮证据 |
| --- | --- |
| SFC 定位 | `packages/source-map/src/inject.ts` 的 `vueTags` 通过 `@vue/compiler-sfc` 读取模板 AST。对普通 HTML 和部分识别的图标组件注入路径、行、列。托管预览编译后仍有 `data-feega-src`，通常没有 Element Plus 子组件内部 DOM 的直接 SFC 标记。 |
| Vite 注入 | `packages/source-map/src/vite.ts` 的插件仅用于 `serve`，以 `enforce: 'pre'` 和 `load` 进入 Vue 编译前，运行时桥经 Vite 客户端或代理加载。附加模式的代理桥与托管模式的 SFC 注入是不同路径。 |
| CSS 写回 | `inspect/src/host/session.ts` 将视觉属性请求交给 `file-edits.ts`，其下的 `packages/live-edit` 负责写回。普通 CSS 与 Tailwind token/utility 是不同路径。本试点验证普通 CSS，Tailwind 未实测。 |
| scoped | `packages/live-edit/src/scoped-rule.ts` 匹配第一个 style 块，存在的 scoped 属性会保留，无 style 时写入普通 `<style>`。Vue 内部选择器可生成 `:deep()`。页面级 fallback 可另建普通块，需审查污染范围。 |
| 循环和绑定 | 最小 fixture 的两个 `v-for` 实例共享 `App.vue:7:5`。改 Padding 写入共享规则，两个实例都会匹配。实测保留 `:class` 和 `:style` 表达式本身，未验证直接改写这些表达式。运行时绑定、父布局与 CSS 级联可能覆盖视觉结果。 |
| Undo 与 Diff | `file-edits.ts` 保存 before/after，撤销时按快照回放。fixture 八项均验证磁盘恢复，产品五次操作均保存 Git Diff 并逐字节恢复。Feega 面板里的 Diff 查看未实测。 |
| 预览与 HMR | CLI 支持 Windows 回环 HTTP 编辑器和 Vite 托管预览。Vue Router 历史路由可返回应用 HTML，SFC 编译及浏览器业务渲染需要另行确认。NetConsole Electron 独立 Vite 在相同工作树接收源码变更。 |
| Codex 协作 | `inspect/src/webview/App.svelte` 提供 Copy for agent，VS Code 文档列出文件、选择器、组件、页面、宽度及状态等信息。建议先用剪贴板交接并附 Git Diff。ACP、MCP 和 VS Code 扩展未安装实测。 |

源码索引见 [GitHub 快照](https://github.com/andreabuttarelli/feega/tree/912b82b934e8d7a4a8366e5c46fc5666ad45f481)、[Feega Vue 文档](https://www.feega.app/for/vue)、[VS Code 集成文档](https://www.feega.app/integrations/vscode)及[扩展商店](https://marketplace.visualstudio.com/items?itemName=AndreaButtarelli.feega)。
