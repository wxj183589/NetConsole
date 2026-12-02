# FEGA-01 安装、隔离与验证

使用 Windows 主机 Node.js 24.18.0、npm 11.16.0、pnpm 11.25.0。研究工具、fixture、npm 缓存及验证脚本存于 Workspace `temp/analysis/feega-device-management-pilot`，证据位于 `reports/ui-live-preview/feega-device-management/`。上游 Git HTTPS clone 连接被重置，改用 GitHub 固定 SHA 源码压缩包。使用 npm 官方 registry 的 `npx --yes --registry=https://registry.npmjs.org feega@0.5.1 --help` 验证安装，同一包的 `cli.cjs` 启动服务。包压缩文件 SHA-256 为 `57c9db7eed8e7db1d25bee1566c39ac5a005f85e755dc1f638a9cd62bd2688b3`。

```powershell
$env:FEEGA_TELEMETRY='0'
$env:DO_NOT_TRACK='1'
npx --yes --registry=https://registry.npmjs.org feega@0.5.1 <renderer-dir> --port 45178 --no-open
```

上游 `inspect/src/host/usage.ts` 任一变量可退出遥测。本轮两项均设置。试点启动窗记录了 Feega 附加编辑器 45174、代理 53767、独立 fixture 编辑器 45176 / Vite 53734、产品托管编辑器 45178 / Vite 62442。原始托管实验编辑器 45177 / Vite 52293 保留失败证据。上述为本轮端口，托管 Vite 下次启动会重选端口。CLI 正常退出用 Ctrl+C。

产品 Renderer 与 Electron 分别安装锁定依赖。Feega 托管进程仅需在专项目录暴露原有编译器，再启动新进程，详见[兼容性](./FEGA_COMPATIBILITY_REPORT.md)。试点不提交 npm 产品依赖、锁文件、Electron 配置或 Vite 配置。

```powershell
$env:NETCONSOLE_DEV_PORT='45173'
$env:NETCONSOLE_DEV_BACKEND_PORT='48123'
$env:NETCONSOLE_DEVTOOLS_PORT='49222'
pnpm dev:codex --isolated-test-data <workspace>/test-data/NetConsole/feega-device-management-pilot
```

使用仓库专用 TEST 入口和 Workspace 标准隔离运行根。需求中给出的盘根预览路径未使用，因为现有隔离入口将显式测试根限制在 Workspace 的 test-data/NetConsole 下。Electron 的 userData、业务数据、日志和临时目录均位于该根。现有 launcher 负责 Vite warmup、Electron 和隔离 Backend 就绪，CDP 只用于连接本轮 Electron。无令牌探测返回 HTTP 401。实际 Electron 设备请求返回 200，五条种入设备只用文档保留地址。未调用设备连接或配置动作。生产、真实开发业务数据库和正式发布制品均无改动。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
```

验证记录包括设备 Renderer 定向 Vitest 8 个文件 86 项、Renderer typecheck 和 production build、Electron typecheck 和 build:main、Python 文档 / Electron Runtime 定向 pytest 共 71 项。构建出现已有 ::highlight 和包尺寸提示。产物只进入本轮工作树的构建输出。以 Workspace Layout 和 Git Diff 门禁收口。

Workspace Layout 起始检查 PASS。最终检查返回 FAIL（NONSTANDARD_OUTPUT_CONTAINER），因为本轮按交付指定路径保留 reports/ui-live-preview。现有检查器只接受已登记的 reports 职责容器。未修改门禁。
