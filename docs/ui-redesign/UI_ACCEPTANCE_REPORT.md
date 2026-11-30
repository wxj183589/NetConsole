# Phase UI-0 验收报告

2026-12-01 · 分支 `codex-A/ui-0` · 基线 `38dcfa89` · 原型自动化通过，用户设计验收待完成。

## 运行与复现

在 `apps/desktop_renderer` 执行以下命令。原型开发地址为 [本机工作台](http://127.0.0.1:4180/)。

```powershell
pnpm exec vite --config prototypes/ui-0/vite.config.ts
```

验证使用独立生产构建的本机 preview，以便检查最终原型的网络隔离和渲染。执行 Playwright 前关闭使用同一端口的开发服务器。

```powershell
pnpm exec vue-tsc --noEmit -p prototypes/ui-0/tsconfig.json
pnpm exec vite build --config prototypes/ui-0/vite.config.ts
pnpm exec playwright test -c prototypes/ui-0/playwright.config.ts
```

设置 `NETCONSOLE_UI0_EVIDENCE` 可将机器可读结果与截图写入项目的 Workspace 报告目录。默认输出在仓库的 `.local/tests/ui-0`。通过 `NETCONSOLE_CHROME_PATH` 可指定本地 Chromium 可执行文件。

## 结果

| 检查 | 结果 |
| --- | --- |
| Workspace 布局及 Change Impact | PASS · 检查通过，原型新增路径 L2，无共享契约命中 |
| 原型 TypeScript 和定向 ESLint | PASS · ESLint 9、TypeScript 推荐规则、Vue essential · 0 errors / warnings |
| 原型 Vite 构建 | PASS · MESH 单独按需加载，图表分块仍有体积提示 |
| Chromium 1920×1080 和 2560×1440 | PASS · 12 用例，8 张截图；检查栏位边界、主区滚动、交互与网络 |
| 现有 Renderer 相关回归 | PASS · 5 文件、129 用例 |
| 现有 MESH 组件可视用例 | PASS · 1920×1080、8 用例 |
| Electron 安装态、实机与真实数据 | NOT RUN · 属于正式迁移验收范围 |

Playwright 在两个分辨率分别检查四页渲染、布局与网络隔离，并验证全局及模块导航、打开和关闭标签、独立 ContextPanel、节点重命名与关联跳转、AC 过滤与空状态、MESH 筛选与共用游标、任务入队和详情审阅。原型页面无业务 API、WebSocket 或外部请求。

## 截图与结果文件

Workspace 成果在 `reports/tests/ui-0`。每个分辨率目录各有四张 PNG，按流程顺序排列。

| 文件 | 验收画面 |
| --- | --- |
| `01-organization.png` | 节点只读详情、组织目录与直属设备 |
| `02-ac.png` | FIT-AP 列表、状态过滤和无线资源详情 |
| `03-mesh.png` | 六指标主备曲线和共享采样时刻 |
| `04-tasks.png` | 任务列表、进度、任务详情与全局任务状态 |

`results.json` 保存两组 Playwright 结果。现有产品 MESH 合成 fixture 的对照截图在仓库 `.local/tests/renderer-visual`，记录本轮源码审计的可视基线。

## 数据影响和后续工作

`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。模拟数据存在浏览器内存，生产入口和产品业务代码未纳入此变更。

设计验收通过后，先接入正式 AppLayout 的窄范围壳层迁移。随后按领域接入原有接口和 UI 组件，并验证站点与 AP 唯一匹配、MESH 真实单位、任务审计和 Electron DPI。届时复测功能开关、恢复标签、Windows 缩放及真机链路。
