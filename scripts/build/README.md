# 构建与发布脚本

本目录负责 PyInstaller/前端元数据、依赖与许可证检查、SBOM、运行工具校验和 Windows 发布编排。它只生成构建产物，不把产物当源码提交。

## 用途与边界

保留共享构建工具和仍有调用者的历史包装脚本；默认交付入口使用独立的 V2 Product 编排，历史包装脚本不再作为 V2 默认运行依赖。

## 主要入口

从仓库根运行 `pnpm --dir apps/desktop_electron run package:v2-product:dual`，详见 [V2 构建](../../docs/release/BUILD_AND_RELEASE.md)。

## 依赖关系

脚本依赖项目虚拟环境、`pyproject.toml`、requirements/constraints、`resources/tools` 和版本/资源 helper；前端构建由 `apps/desktop_renderer` 的 pnpm 脚本负责。

## 数据与状态

输入为源码、锁定依赖、版本和审计清单；构建状态、spec、日志和中间制品只进入 `dist/` 下的受控临时路径，不写入 `src/`。PyInstaller Backend 中间输出固定在 `dist/_build/backend-release/`，正式安装包及其元数据只持久化到 `D:\study\NetConsole-Workspace\release\<version>`。

## 测试与修改

修改构建参数、来源或制品清单时运行 build/release、PyInstaller inventory、license/SBOM 和 runtime Guard 测试，并检查 Windows smoke。

## 生成与清理

允许生成 PyInstaller 临时 build/spec、安装包和 SBOM；失败或验收后使用已有清理脚本清除临时输出。`all-build-output` 可以清理整个仓库 `dist/`，但不得删除 `D:\study\NetConsole-Workspace\release` 或用户数据。

## 相关文档

参见 [构建与发布](../../docs/release/BUILD_AND_RELEASE.md)、[第三方依赖](../../docs/release/THIRD_PARTY_DEPENDENCIES.md) 和 [仓库目录规范](../../docs/development/repository-layout.md)。
