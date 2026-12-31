# W330-05｜Windows 产品化缺口

## 1. 证据分层结论

| 能力 | CODE | AUTOMATION ASSET | PRODUCT | WINDOWS | 状态 |
| --- | --- | --- | --- | --- | --- |
| Electron 正式入口 | 有 | 有 | 未运行 | 未运行 | NOT VERIFIED |
| Backend 受管启动 | 有 | `real-backend.test.ts` | 未运行 | 未运行 | NOT VERIFIED |
| Renderer↔Backend 通信 | 有 | Electron tests | 未运行 | 未运行 | NOT VERIFIED |
| 四库初始化/冷读 | 有 | 有 fixtures/tests | 未运行 | 未运行 | NOT VERIFIED |
| 正常退出/排空 | 有 | Product-like tests | 未运行 | 未运行 | NOT VERIFIED |
| 异常退出/恢复 | 有部分保护 | 有 synthetic/native candidates | 未运行 | 未运行 | NOT VERIFIED |
| GUI 窗口/DPI | 有 Electron shell code | 有窗口测试资产 | 无本轮截图 | 无本轮实测 | BLOCKED |
| Windows Socket/句柄释放 | 有清理代码 | Windows-specific tests are present/skip-gated | 无日志 | 无日志 | NOT VERIFIED |

本轮没有 Windows 机器、Electron GUI 运行记录或原生资源快照，不能把源码/自动化资产升级为 Product/WINDOWS 通过。

## 2. 正式入口源码证据

`src/netconsole/backend/electron_runtime.py:237-289` 的 `build_app()` 调用 `create_app(RuntimeMode.DESKTOP)`。`electron_runtime.py:713-775` 创建 listener、构造 app、启动 `_DesktopUvicornServer` 和控制线程。`electron_runtime.py:776-825` 在 server 退出后校验 collection drain，并在 `DRAIN_UNCONFIRMED` 时返回 4。

`src/netconsole/backend/api/main.py:1640-1650,850-884` 在 desktop app 中初始化并启动 Ground unattended supervisor；这证明正式入口存在 Ground 运行时，但不证明 Windows 上全部业务已经由唯一控制面接管。

## 3. 当前测试资产（未执行）

- `apps/desktop_electron/tests/real-backend.test.ts:40-141`：真实 Python backend manager/health/control-pipe 资产。
- `apps/desktop_electron/tests/persistent-catalog-ac-batch-lifecycle.test.ts:63-176`：Product window/site switch and reopen lifecycle 资产。
- `apps/desktop_electron/scripts/integer-runtime-syslog.test.mjs:89-151`：Windows skip-gated TCP/UDP same-port and cold-evidence 资产。
- `apps/desktop_electron/tests/shutdown-failure-process.test.ts:12-52`：Linux/macOS skip-gated synthetic Ground drain failure 资产。
- `tests/test_v2_product_runtime_syslog.py`：Product-like in-process syslog, Raw, drain, recovery, failure and concurrency cases。

本轮 `pytest` 不可用（`ModuleNotFoundError`），没有安装全局依赖；Node/Electron 测试也未运行。因此这些文件只能标为 TEST ASSET，不能标为 PASS。

## 4. P0/P1/P2 缺口

### P0-1｜正式产品闭环缺少 Windows 证据

影响：无法确认 Electron 启动身份、四库冷启动、正常退出、异常恢复和资源释放是否在目标操作系统成立。

最小修复/验收：ROG 在 Windows 上运行版本锁定的 Product smoke，保存 Build ID、SHA、数据根、四库 manifest、PID/Socket/句柄和退出/重绑定证据。

### P1-1｜双控制面与 Windows 资源释放需同一份证据

影响：Catalog 和 Ground 代码各有生命周期，单独测试一个应用或 synthetic helper 不能证明正式 Electron 的全局 stop/drain。

验收：同一 Electron 进程同时覆盖 Catalog finite owner、Ground resident listener、Syslog TCP/UDP、Quick Ping/Heartbeat/MR；检查单源停止不误伤其他来源，全局停止无残留。

### P1-2｜异常退出恢复证据缺失

验收：强退 backend、强退 Electron、writer exit、drain timeout、冷启动；核对 Task/Session/Generation、Raw receipt、Facts/Current/History 和新 PID/Socket。

### P2-1｜GUI/DPI 实测材料缺失

验收：Windows 1080p/2K、100/125/150% DPI，保存正式 Electron 窗口截图和窗口外壳对照。浏览器截图不能代替。

## 5. 结论

Windows 产品化状态为 `NOT VERIFIED`，环境缺失的 GUI/原生资源实测项为 `BLOCKED`。本轮不以 Linux 或 synthetic test 替代 Windows 验收，也没有宣称 RC/正式交付。
