# NetConsole V2 Scripts / Tests 第三轮实际清理执行报告

## 1. 执行边界与基线

- 仓库：`wxj183589/NetConsole`
- 执行分支：`audit/v2-web-scripts-tests-cleanup-20261228`
- `nc-v2` 基线：`1993999efb03bfd992302a781e430d2899491263`
- 第二轮审计提交：`1e4a56aa63231e0c9b229a0efb72e010b3e75116`
- 本轮实际清理提交：`b949bec12267f724153b20c364a64bee607bb2d4`
- 远端回读：`origin/audit/v2-web-scripts-tests-cleanup-20261228` 与本地提交一致。

本轮没有修改 `nc-v2`，没有合并、强推、`git clean`、`git reset --hard`、数据库、原始日志、`.venv`、`node_modules` 或 V1 原始代码。没有修改生产业务服务；修改范围限于 Electron 入口、打包/测试入口、测试断言和说明文档。

## 2. 实际清理结果

### Scripts

第一、二轮实际扫描基线为 233 个脚本。本轮删除 1 个、增加 1 个正式 Node 测试编排器，净脚本数量不因测试门禁增加而膨胀：

| 动作 | 路径 | 结论与证据 |
|---|---|---|
| 删除 | `apps/desktop_electron/scripts/package-portable.mjs` | 旧 portable 包装器；唯一实际入口是旧 `package.json` 脚本。功能已由 `package-v2-product.mjs --target portable` 完整替代。删除前核对了 package scripts、CI、Python 测试、Electron 测试和文档引用；活动引用已同步迁移。 |
| 新增 | `apps/desktop_electron/scripts/run-node-contracts.mjs` | 明确枚举并执行 26 个 `node:test` 文件，断言文件数为 26；作为 Electron CI 的独立门禁。 |

没有删除历史协议解析、MR/MESH 原始数据处理、数据库迁移/恢复、历史数据转换或现场排障脚本。第二轮标记为 C/D/REVIEW 的脚本继续保留。

### Tests

第二轮测试资产基线为 1,415 个。本轮删除测试 0 个；修改 2 个入口相关测试文件以移除已删除脚本的失效引用，并使路径断言按平台运行：

- `apps/desktop_electron/tests/packaging.test.ts`
- `tests/test_electron_packaging_launchers.py`

没有删除 V2 业务测试、四库/数据一致性测试、采集生命周期、无人值守、Raw/历史回放、设备身份/FIT-AP、协议解析、迁移、Windows/Electron、异常恢复或长稳测试。

## 3. 26 个 Node 测试状态

新增入口：

```text
pnpm --dir apps/desktop_electron run test:node-contracts
```

该入口在 CI 中运行于 `.github/workflows/engineering-hardening.yml` 的 `electron` job（`windows-latest`）。本地 Linux 沙箱实跑结果：

| 总测试 | Passed | 环境受限失败 | Windows-only Skip |
|---:|---:|---:|---:|
| 171 | 153 | 14 | 4 |

14 个失败由平台前置条件造成：12 个 `integer-runtime-contract.test.mjs` 需要 canonical Windows TEST 根，2 个 `v2-product-packaging.test.mjs` 需要 Windows `cmd.exe`/Corepack 行为。4 个跳过项是实际 Windows launcher、Quick Ping、Syslog、Heartbeat 测试。Linux 结果没有被改写为通过；正式门禁由 Windows CI 真实执行。

入口默认语义已改为：

- 无参数：V2 Product。
- `--v2-integer-runtime`：仅未打包、完整且最后一个显式参数允许进入 TEST runtime。
- 明确的 Catalog 参数：仅按现有 Catalog 入口规则处理。
- 已打包产品拒绝 TEST/Catalog 参数和未知 Legacy 控制参数。

## 4. Electron 默认入口与 Packaging

### 默认入口

`apps/desktop_electron/src/main/entry.ts` 不再把无参数启动路由到旧 `legacy` 回调。无参数 Electron 启动进入 `v2-product-entry`；旧 `src/main/index.ts` 仍保留为显式整数 TEST runtime 的隔离测试宿主，不再是正式默认入口。

### 默认打包

`apps/desktop_electron/package.json` 的默认链已调整为：

- `build`：主进程/Preload + `build:renderer:v2-product`。
- `package:prepare`：强制 `--v2-product`。
- `package:dir`：V2 Product 目录构建。
- `package:portable`：`package-v2-product.mjs --target portable`。
- `package`：V2 Product portable + NSIS 双目标。
- `smoke:package`：V2 Product 双目标后继续运行 `package-smoke.mjs`。

`package-smoke.mjs` 的默认 unpacked 根已改为 `dist/electron-v2-product/win-unpacked`，也可用 `NETCONSOLE_V2_PRODUCT_UNPACKED_ROOT` 显式指定。原有 smoke 检查没有被删除或替换成空操作。

### 仍保留的显式旧链

`package:full` 与 `scripts/build-edition-installer.mjs` 本轮没有删除。它们仍被 `scripts/build/package_windows.ps1`、构建脚本、现有文档和安装器契约测试引用，属于需要 ROG 后续确认的显式兼容/发布链，而不是 V2 默认入口。本轮已证明它们不再被默认 `package`、`package:dir`、`package:portable` 或 `smoke:package` 调用，因此归为 REVIEW/B，不宣称已经完成全量 Legacy 删除。

## 5. 验证结果

| 验证 | 结果 |
|---|---|
| 入口定向 Node 测试（persistent launch + static product） | 38/38 passed |
| Electron packaging Vitest | 29/29 passed |
| 26 文件 Node contract gate | 153 passed / 14 Linux 环境受限失败 / 4 skipped，共 171 |
| Electron 全量 Vitest | 433 passed / 33 环境或平台受限失败 / 5 skipped，共 471、55 files |
| Electron TypeScript | passed，0 errors |
| V2 Renderer build (`NODE_OPTIONS=--max-old-space-size=4096`) | passed；仅有 CSS pseudo-element 和大 chunk warning |
| `pnpm --dir apps/desktop_electron run build` | 未完成：主进程 esbuild/typecheck 完成，Linux 的 Go helper shim 在 `go build` 处返回 `Go: Unknown option: build`；需 Windows runner 验证 |
| Python packaging pytest | 未执行：当前环境没有 `pytest` 可执行文件；测试文件 AST 语法检查通过 |
| `git diff --check` | passed |

Electron 全量失败来源已核对为 Linux 不支持 Windows 绝对路径/注册表/`cmd.exe`、外部 Windows 可执行文件不存在，以及当前工作区没有 `.venv` 的真实 Backend 集成测试；没有据此删除或屏蔽测试。

## 6. 保留与未处理事项

- 保留 V1 历史数据库读取、CSV/工作簿转换、UUID→整数 ID 映射、WMESH/MR 原始解析、协议规则、历史迁移和一致性验证能力。
- 保留第二轮 C/D/REVIEW 脚本与测试；它们尚无足够证据证明失效或被完整替代。
- 未删除 `package:full` 显式安装链，原因见上文；需要 ROG 决定是否先迁移 `package_windows.ps1`、Python installer 和对应 Windows 门禁，再进行下一批删除。
- 未运行真实 Windows portable/NSIS 包、Windows GUI smoke、完整冻结 Backend smoke；当前 Linux 环境不能提供这些证据。
- AOCI 索引中存在历史路径记录；当前没有 `aoci` 可执行程序，且仓库治理规定不得手工改写 `aoci.code.txt`，因此没有伪造更新该认知文件。历史归档记录保持不变。

## 7. ROG 需要确认

1. 是否将 `package:full` 及其 `build-edition-installer.mjs` 作为独立发布兼容链继续保留，还是先完成 Windows installer 迁移后在下一批退役。
2. 在 Windows CI/本地 Windows 上复跑 26 个 Node 测试、V2 portable/NSIS、`package-smoke` 和 Python packaging pytest，并回填真实通过数。
3. 是否授权下一批只处理已完成迁移证据的第二组 REVIEW/B 资产；本轮没有越过证据不足项。
