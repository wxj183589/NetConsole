# V2 构建与发布

NetConsole V2 是唯一正式产品，研发、集成和交付以 `nc-v2` 为准。V1 仓库、提交与原始数据只读保留，批量历史导入暂缓。 依赖安装见[开发运行](../../README.md)。

## NetConsole V2 R1 Windows 产品包

V2 产品包使用独立的 `com.loveok.netconsole.v2` App ID、锁定的 Electron 版本和
`NetConsoleV2` 可执行文件名。当前正式 Windows target 只提供 x64 Portable 与 x64
NSIS；默认 Electron 构建、启动和打包入口均已指向 V2，V2 产品编排也用于不安装的 unpacked 目录验证：

```powershell
pnpm --dir apps/desktop_electron run build
pnpm --dir apps/desktop_electron run start
pnpm --dir apps/desktop_electron run package:v2-product:dual
```

推荐使用双制品编排：它只执行一次 `runPackagePrepare()`（内部调用 `package.mjs --v2-product`）、一次 V2 product 生成和一次
`--dir`，然后对同一个已校验的 `win-unpacked` 目录分别使用
`--prepackaged` 生成 Portable 与 NSIS，避免重复 PyInstaller、Renderer 和 Electron
提取。也可以单独运行 `package:v2-product:portable` 或
`package:v2-product:nsis`；如果已有已校验目录，追加
`-- --prepared-dir <绝对 win-unpacked 路径>`，不会重新准备源码或 Backend。

NSIS 在实际构建前会检查 `allowOnlyOneInstallerInstance.nsh` 的完整路径；达到
Win32 `MAX_PATH` 时直接失败并给出 `V2_NSIS_TEMPLATE_PATH_TOO_LONG`，不执行构建。
如需短路径，只能显式设置已预装且已验证的 packager 根：

```powershell
$env:NETCONSOLE_V2_PACKAGER_ROOT = 'D:\<approved-short-packager-root>'
pnpm --dir apps/desktop_electron run package:v2-product:dual

# 只重试已有 win-unpacked，不重复 PyInstaller/Renderer/Electron 生成
pnpm --dir apps/desktop_electron run package:v2-product:nsis -- `
  --prepared-dir 'D:\<workspace>\dist\electron-v2-product\win-unpacked'
```

该根目录必须同时携带与项目完全相同的 `pnpm-lock.yaml`、锁定的
`electron-builder` 版本、CLI、`app-builder-lib` 清单和 NSIS 模板；脚本逐项校验
版本、锁文件及关键文件 SHA-256。不匹配即停止，不自动安装依赖，不修改系统长路径、
安全策略或全局 PATH，也不写入生产数据。V2 NSIS 使用 per-user 配置，不引用旧 V1 的
`build/installer-data-root.nsh`，不会发布旧的 HKLM `DataRoot` 配置；产品仍使用自身
固定的 V2 operator authority，启动失败时不回退到旧运行时。当前 R1 允许未签名构建，
不要求证书；这些命令只定义官方构建目标，不替代 Windows 安装、卸载和真实设备验收。

## 升级与维护

Electron 的 `app.getPath('appData')/NetConsole-V2-Operator` 仅是 V2 operator authority；业务 DataRoot 必须由 Electron 启动配置显式提供，并通过 `NETCONSOLE_DATA_ROOT` 传给受管 Backend。当前构建明确不引用 V1 `build/installer-data-root.nsh`，也没有证据证明 NSIS 已完成业务 DataRoot 选择/持久化接线；该项保留为 Windows 验收与 ROG 集成事项。仅在专用测试账户启动，避免接触真实数据。已有目录异常时保留现场，不删除重建，不回退旧库。升级前关闭运行实例，核对来源提交及制品哈希，保留可恢复副本。在独立 Windows 账户验证首次启动、已有目录重开、卸载后数据保留和异常退出。记录实际结果。

旧 Full 外层构建入口及 `package:full` 已从 `nc-v2` 退役。旧版构建资料见[Full 安装与旧注册表策略归档](../archive/v1-packaging.md)，旧源码保存在冻结的 `nc-v1`。
