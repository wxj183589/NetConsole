# NetConsole V2 CW 集成验收

原集成验收记录基线为 GitHub `nc-v2@99039568125bc77f0ab41b76eb468095bcfa0252`。源码验收使用 Windows、Node.js 24.18 和 Python 3.14。CW 来源止于 `0688208c090cf9ad7ddf7b9d9b11cb58793fe63e`。首先以 A178 正式提交 `30463468913bc5cdb00b63e362c532e1002a455b` 为父逐笔应用，再以包含 J001 的 `ceba9233feb8185bf49c17c29716c4925f122ec7` 为父重组最终候选。两次均无 cherry-pick 冲突，最终六笔改动与来源一致，`git range-diff` 仅显示来源尾注差异。[CW 原始验收记录](../investigations/CW-product-acceptance.md)

后续 GitHub 回读 `bb22eb324643ccb6bd6d963943c7762bb8c1dc85` 继续包含六项集成和独立 Backend Build ID。另核对 `cw/w240d-w241-35a55ba@12ea70ebb792021502e1e36bf07b4c0495ac2248`，唯一独有提交只修改文档，未见新增交付记录。该候选需将旧 `--electron-backend` 修正为正式 `--v2-product-child`，并区分普通 Backend 环境变量与 Product 首次局点选择、后续授权回读。本次未合入这批候选文档。[正式启动器](../../apps/desktop_electron/scripts/persistent-catalog-launch.mjs) · [打包入口检查](../../apps/desktop_electron/scripts/package-smoke.mjs)

| 来源 | 线性集成 |
| --- | --- |
| `9cc1c1086` 设备空清单、筛选和写权限 | `87f882c4b` |
| `c364b59d0` Ground 原生周期时间 | `965c8128d` |
| `967e8ae69` Product 导航和设备懒加载 | `0fee8f574` |
| `2d10a4d9b` 关于页 Renderer 构建身份 | `754215d1b` |
| `3b357072d` 三项原生 GET 对照 | `fb0ec3222` |
| `0688208c0` 交接文档及窗口取证脚本 | `66c392eb2` |

GitHub `nc-v2@31c0fa82938c8de0a446943240f576d9e9718b3a` 回读确认上述六笔集成及独立 Backend Build ID 均为主线祖先。其后的 F192/C186 复验涉及常驻计划执行历史和任务中心显示。该组 61 项后端、206 项 Renderer 回归和类型检查通过，按组合源码 `aa820ec14c80de042d3f15f1c6edd76aa22c1896` 留证。[常驻计划契约](V2-Resident-Plan-Lifecycle.md)

最终测试 SHA 为 `7d445584324dad9d3aaf95324c9a6dc8535212da`。第七笔修改既有 Node 构建测试，原断言把 `transformIndexHtml` 当字符串处理，新版本返回 `{ html, tags }`。修正后验证标题、HTML 标签与 JSON 清单的 Build ID 和构建时间、同次构建固定快照，以及新构建继续拒绝前后端来源元数据不一致。[构建契约](../../apps/desktop_renderer/vite.build-profile.node.mjs)

## 候选验证

| 验证 | 实际结果 |
| --- | --- |
| Renderer Vitest，7 文件 | **326 PASS，0 FAIL，0 SKIP**。覆盖设备清单、Product 路由与懒加载、Ground、关于页、无人值守 API 及原生 GET 合同。GET 对照使用产品要求的 Python 3.13+，本次实际用 3.14。默认解析器 3.10 的首次运行在生产源码泛型语法处失败。 |
| Electron Vitest，4 文件 | **60 PASS，0 FAIL，3 SKIP**。核对 Backend Manager、通用与 Persistent Preload、Shell 合同。Windows 已有跳过项为开发终端回放边车三场景。 |
| Vite 构建合同 | **2 PASS，0 FAIL，0 SKIP**，使用 `node --test vite.build-profile.node.mjs`。 |
| 类型与 Product Renderer 构建 | **PASS**。Electron `tsc --noEmit -p tsconfig.json`，Renderer `vue-tsc -b` 和 `vite build --mode v2-product` 从候选工作树执行。HTML 构建标签与 JSON 清单一致，SHA 为本次测试提交且标记干净。产物中未发现独立旧设备页 chunk。Vite 报告大分块提示，构建完成。 |
| C181 叠加预览 `14c33ec4a2d8e9a1018c0d165559ebc9e7c0e18c` | **233 PASS，0 FAIL，0 SKIP**，Renderer `vue-tsc --noEmit -p tsconfig.app.json` 通过。与 CW 共同修改的 `v2IntegerUnattended.ts` 自动合并。Ground 用 `/status.cycle`，常驻计划用 `/plan.management.execution`。该组证据为前端消费者验证。 |

三项 GET 对照覆盖设备 Inventory、无人值守状态和已导入 Quick Ping 历史，比较实际请求路径与 Python 路由注册，并检查局点参数及无人值守 Launch 参数。[GET 契约测试](../../apps/desktop_renderer/src/router/productCapabilities.test.ts)

## 构建身份和现场范围

关于页以 Electron `getAppInfo` 返回的应用版本、运行平台和打包标记为应用事实。在正式随包运行时读取 Renderer 构建标签，校验格式后展示 Build ID、源码 SHA 和时间，标记应用版本偏差。缺少可信标签时显示未核验。CW 集成基线的 Product Bridge 尚无 Backend Build ID。G034 `096b811b0` 已接入受管 Backend 的构建身份，以当前已认证就绪子进程提供的自身内嵌元数据为准。C185 `84d4066ac` 消费该字段并在源码模式、运行代次变化或证据缺失时显示未核验。组合候选 Renderer 257 PASS，类型和 Product Renderer 构建通过。同一源码 SHA 的正式制品运行、Windows 原生 About 和 GUI 仍待验。[Product Bridge](../../apps/desktop_electron/src/main/persistent-catalog-entry.ts) · [关于页](../../apps/desktop_renderer/src/views/system/NativeMaintenanceWorkspace.vue)

F 在 `0c16e195e8a5fca1e2c76cb4bddd78cc07e9e1de` 的受管源码 Product child 确认首启和冷启动的认证 readiness 均省略 Backend Build ID，源码模式据此显示 `UNKNOWN`。本次集成范围为源码、合同测试和 Product Renderer 构建。当前同源安装包、VM GUI、不同分辨率及 DPI、真实设备和数据均为 **NOT VERIFIED**。Windows 取证脚本已随来源迁入。[窗口取证](../../scripts/maintenance/capture_product_window.py) · [V1 运行隔离](V2-V1-Runtime-Isolation-Acceptance.md)
