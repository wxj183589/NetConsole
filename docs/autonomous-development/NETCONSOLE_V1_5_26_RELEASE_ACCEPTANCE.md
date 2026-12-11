# NetConsole v1.5.26 发布候选验收报告

## 1. 结论

最终状态：**PARTIAL**。

v1.5.26 的版本、更新日志、Full 安装包和 Portable ZIP 已从候选分支构建并归档。Full 打包链和其内置 package smoke 通过；Portable ZIP 静态内容检查通过，但 Portable 运行 smoke 在 Backend 已 ready、Renderer 已 interactive/stable 后以退出码 2 结束，因此不能标记为完整 PASS。按用户要求未执行全量测试，也未将真实安装、升级、卸载、WPS/Excel、现场设备和长时间稳定性验收标记为 PASS。

## 2. 构建身份

| 项目 | 实际值 |
| --- | --- |
| Branch | `codex-A/release-v1.5.26` |
| Build commit | `727ef2e56d912a996989dfdfa9f16227ecbea6f0` |
| Version | `v1.5.26` / `1.5.26.0` |
| Build number | `0` |
| Packaged dirty | `false` |
| Published | `false` |
| Candidate remote | `github/codex-A/release-v1.5.26` |
| Main changed/pushed | `0` / `0` |

Full 安装包的构建时间为 `2026-12-11T10:15:18Z`，Portable 包的构建时间为 `2026-12-11T10:18:04Z`；两者均对应同一 Build commit。

## 3. 本轮修改

- `src/netconsole/core/version.py`：版本递增到 `v1.5.26`。
- `apps/desktop_electron/package.json`：Electron 版本和产品标题递增到 `1.5.26`。
- `apps/desktop_renderer/index.html`：窗口标题递增到 `v1.5.26`。
- `docs/CHANGELOG.md`：新增 v1.5.26 候选条目，记录 AP 归属、AP 设计、Console、H3C 解析、组织/基础数据、Task Center/Task DB 与发布边界。
- `src/netconsole/docs/changelog.md`：使用现有同步脚本从主 Changelog 生成，未手工维护第二份内容。
- `docs/dev/release-source-of-truth.md`：记录主 Changelog 与 runtime Changelog 的生成关系。
- `tests/test_version_build_identity.py`、`tests/test_changelog_sync.py`：更新候选版本断言。
- `docs/autonomous-development/NETCONSOLE_V1_5_26_RELEASE_ACCEPTANCE.md`：本报告。

本仓库没有单独的 English CHANGELOG 文件，本轮未新增重复文件。

## 4. 测试与验收

| 检查项 | 状态 | 证据 |
| --- | --- | --- |
| 版本/Changelog 定向 Python 测试 | PASS | 8 passed |
| Ruff | PASS | changed Python/build/test files |
| Python byte compile | PASS | changed Python/build/test files |
| Renderer shell-copy 定向测试 | PASS | 2 passed |
| Electron Main/Preload、Renderer production build | PASS | package build output |
| PyInstaller Backend、依赖约束、外部工具、SBOM/NOTICE | PASS | package build output |
| Full package smoke | PASS | Full installer release metadata/package chain |
| Portable ZIP 静态检查 | PASS | 2,156 entries；包含主程序、app.asar、portable.mode；无 node_modules/test-data/开发数据库 |
| Portable runtime smoke | FAIL / PARTIAL | Backend ready、Renderer interactive/stable 后 exit code 2 |
| 全量 Python 回归 | NOT RUN | 用户明确要求不全量测试 |
| 全量 Renderer 测试 | NOT RUN | 用户明确要求不全量测试 |
| 全量 Electron/Vitest 测试 | NOT RUN | 用户明确要求不全量测试 |
| 真实 GUI 安装/升级/卸载 | NOT VERIFIED | 当前任务未进行 VM/真实安装验收 |
| WPS/Excel、现场设备、长期稳定性 | NOT RUN / NOT VERIFIED | 不在本轮可验证证据内 |

Renderer 构建出现已有的 LightningCSS `::highlight` 警告和大 chunk 警告，未因本次版本递增扩大修改范围。

## 5. 归档制品

归档目录：`D:\study\NetConsole-Workspace\release\v1.5.26\build-0-727ef2e5`

| 制品 | 大小 | SHA-256 | 状态 |
| --- | ---: | --- | --- |
| `NetConsole-Full-1.5.26.0-727ef2e5-x64-setup.exe` | 162,321,239 bytes | `03c2c5ff7206cbd73f9fa4f08d2c689ebcf1ead6d5cfb983e21cea4264e2de06` | PASS；未签名；真实安装未验证 |
| `NetConsole-1.5.26-portable.zip` | 219,933,411 bytes | `f2ee9b6cd8da0009c2d3a122569e5a48e293aa6a3c077f33f2463568e829c74d` | 静态 PASS；运行 smoke PARTIAL |

归档同时包含 `ARTIFACT_MANIFEST.json`、`SHA256SUMS.txt`、`BUILD_SUMMARY.md`、`TEST_SUMMARY.md`、`INSTALLER_SMOKE.md`、`PORTABLE_SMOKE.md` 和 Full installer release metadata。

## 6. Git 交付边界

- 候选分支已推送到 `github/codex-A/release-v1.5.26`。
- 未修改或推送 `main`。
- 未创建 GitHub Release。
- 未删除远端分支。
- 未使用 Force Push。
- 本轮只提交版本、日志、测试断言和报告；未提交主工作树中既有的 `.agents/skills/`、`docs/research/` 等无关未跟踪内容。

## 7. 安全标记

```ini
PRODUCTION_DATA_MODIFIED=0
PRODUCTION_DATABASE_MODIFIED=0
PRODUCTION_WAL_SHM_MODIFIED=0
HKLM_MODIFIED=0
PACKAGED_DIRTY=false
SOURCE_MAIN_MODIFIED=0
GITHUB_RELEASE_PUBLISHED=0
REMOTE_MAIN_PUSHED=0
FORCE_PUSH=0
```

## 8. 剩余事项

1. 定位并修复 Portable runtime smoke 的 exit code 2 后，重新执行 Portable runtime smoke 并更新归档哈希（如制品变化）。
2. 在具备授权的隔离 Windows 环境完成 Full 安装、升级、卸载和回滚验证。
3. 由用户决定是否进行全量测试、WPS/Excel、现场设备和长期稳定性验收。

本轮不通过降低测试标准来宣称完整发布 PASS。
