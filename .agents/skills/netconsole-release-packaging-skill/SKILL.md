---
name: netconsole-release-packaging-skill
description: "NetConsole V2 Windows Portable、NSIS、PyInstaller Backend、Electron Builder、制品来源与发布验收。单个业务功能修改不使用。"
---

# 目标

仅从已核实的 `nc-v2` 提交生成 V2 交付候选。先读 `docs/release/BUILD_AND_RELEASE.md`、`apps/desktop_electron/package.json` 和 `apps/desktop_electron/scripts/package-v2-product.mjs`。

# 工作流程

1. 核实 Windows x64、两个工作区锁文件、Python 构建依赖和 pnpm 11.16.0。不得改锁或放宽来源检查来绕过错误。
2. 在 `apps/desktop_electron` 执行 `pnpm package:v2-product:dual`。只验证解包目录时用 `pnpm package:v2-product`。旧 Full 安装器及 HKLM 数据指针不适用。
3. 核对 `dist/electron-v2-product` 下的输出和元数据。复用已有目录时通过 `--prepared-dir` 交由脚本验证来源与 app.asar 摘要。失败保留证据，不覆盖已有制品。
4. 分别记录提交、文件摘要、依赖与许可证检查、签名状态、Windows 安装、升级、重开与卸载结果。保护 operator 目录和原始数据。构建成功不等于现场验收或授权发布。

# 失败报告

记录失败命令、阶段、退出状态和未验证项。日志脱敏，禁止提交凭据、运行数据或制品。
