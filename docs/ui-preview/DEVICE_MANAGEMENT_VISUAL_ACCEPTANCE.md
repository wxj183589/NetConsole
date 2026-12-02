# FEGA-01 设备管理可视验收

本轮用 Feega 的本地编辑协议发送与面板相同的写入和撤销请求，通过 Playwright 连接真实 Electron Renderer。Kiteline 固定 CDP 和浏览器启动器不可用，本轮无 Feega 浏览器鼠标操作录像。实际 Electron 截图和操作记录在 Workspace 的 `reports/ui-live-preview/feega-device-management/`。

| 试点 | Feega 写回及 Electron 结果 |
| --- | --- |
| 左侧分组宽度 | 定位到 DeviceGroupPanel 的 aside，CSS 写回成功，宽度仍是 232px。现有 flex-basis 和工作区状态控制实际尺寸。 |
| 表格行高 | 从设备表格宿主应用 scoped `:deep()` 到单元格，40px → 46px，撤销回 40px。 |
| 右侧详情宽度 | 定位到详情内容节点并写回宽度，面板仍为 384px。外层 ContextPanel 由 `--device-context-width` 和工作区状态控制。 |
| 工具栏间距 | 通过编译模块上的 Feega 标记定位，8px → 12px → 8px。路由与页面 timeOrigin 相同，Electron 无重启。 |
| 表格字体与密度 | scoped 深选择器将字体 14px → 15px，撤销回 14px。行高见上，产品密度切换未验收。 |

每项均保存 `feega-*.diff`，撤销后 Vue 文件逐字节恢复。现有 scoped style 块保留。Feega 有时新写局部 class 或补充规则，且可能重排局部声明和换行符，正式改动应人工读 Diff。全页视觉外溢未做跨页面回归。

两次尺寸测试使用**真实 Electron 的模拟 Renderer viewport**。原生窗口外框为 2560×1392，矩阵中的 1920×1080、2560×1440 均是截图像素，不是原生窗口尺寸。两档均验证演示设备列表、分组折叠/展开、车站过滤到 3 项、搜索 SW01 后 1 项、打开其详情、清空恢复 5 项和单页分页禁用状态。30 个记录到的设备列表/分组只读请求均返回 200，无捕获到的页面异常。表格溢出滚动、翻页、两设备详情切换和原生窗口双尺寸未完整覆盖。

| 验收项 | 结果 |
| --- | --- |
| Feega 安装 | PASS |
| Vue 3 兼容 | PASS |
| Vite 兼容 | PARTIAL，托管模式依赖编译器可见性，附加模式无定位标记 |
| Vue 元素定位 | PARTIAL，编译标记与协议定位通过，鼠标选取待验 |
| CSS 源码写回 | PASS |
| scoped 样式安全 | PARTIAL，试点写入既有 scoped，普通 style fallback 有外溢风险 |
| Diff 与撤销 | PARTIAL，Git Diff 与工具撤销通过，编辑器 Diff 界面未验 |
| HMR | PASS，Feega 写回后真实 Electron 同路由更新 |
| 设备管理真实页面 | PARTIAL，Electron 实页已验，Feega 浏览器未验 |
| Electron 实际验证 | PASS，源码 Electron、隔离 Backend、HMR 和读操作 |
| 1920×1080 | PARTIAL，真实 Electron 的模拟 viewport |
| 2560×1440 | PARTIAL，真实 Electron 的模拟 viewport |
| 数据根隔离 | PASS，使用项目标准独立测试根 |
| 生产构建不受影响 | PASS，Renderer build 与 Electron build:main，正式安装包未发布 |

重点证据为 `electron-before-*.png`、`feega-writeback-electron-*.png`、`electron-search-detail-*.png`、`feega-toolbar-electron.json`、`feega-device-edits.json`、`electron-interactions.json` 和 `feega-fixture-edit.json`。
