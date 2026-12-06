# AP 布点设计 CAD 画布拖动定向验收（2026-12-07）

状态：PASS（限本轮拖动交互）。分支：`codex-A/ap-engineering-interval-association-20261206`。真实开发数据 `D:\NetConsoleData-dev` 仅用于只读页面验收；`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。

## 修改与根因

原绘图视口虽有横向拖动事件，却未限制绘图文字的浏览器原生选择。左键在 SVG 文字上拖动时，文字选择与画布平移同时发生。

现在仅对 `.preview-viewport` 及其绘图子元素设置 `user-select: none`。左键移动满 5px 后进入抓取状态，使用现有滚动容器平移并捕获指针；释放、取消、丢失捕获和窗口失焦均清理状态。实际拖动后的点击被拦截，未拖动的 AP、车站点击继续生效。失焦时也释放已捕获指针。未改动工程坐标、轨道、AP 数据和颜色。

## 定向验证

- `pnpm exec vitest run src/components/rail-transit/RailApDesignConstructionPreview.test.ts`：12/12 通过。覆盖阈值、平移、拖动后误点击、车站单击和失焦释放。
- `pnpm build`：通过，包含 `vue-tsc -b` 与 Renderer 生产构建。构建仍输出既有 `::highlight` 和大 chunk 提示。
- `git diff --check`：通过。
- 未运行 Renderer、Python 或 Electron 全量测试。

真实 Electron 使用 V2 草稿（190 个设计点），在 1920×1080 和 2560×1440 分别操作 AP 编号、公里标、车站名称和空白处。各处左键拖动均产生平移，选中文字为空；拖动中为 `grabbing`，释放后为 `grab`。连续反向拖动、移出绘图视口再移回后状态恢复；单击 AP 显示详情，单击车站进入聚焦。操作记录：`D:\study\NetConsole-Workspace\reports\tests\ap-design-preview-two-20261206\electron-pan-audit.json`。

截图：

- `D:\study\NetConsole-Workspace\reports\tests\ap-design-preview-two-20261206\pan-electron-1920x1080.png`
- `D:\study\NetConsole-Workspace\reports\tests\ap-design-preview-two-20261206\pan-electron-2560x1440.png`

当前组件提供缩放按钮，未实现滚轮缩放；本轮未修改缩放行为。预览与编辑共用此绘图视口，样式和事件规则一致。PR #135 保持 Draft。
