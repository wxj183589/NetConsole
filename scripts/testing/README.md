# 产品测试脚本

## 用途与边界

本目录保存产品测试入口，不承担打包、发布或业务采集。当前核对 RC 安装版、免安装版和旧版的身份隔离。

## 主要入口

在仓库根运行 `node --test scripts/testing/check_rc_packaged_identity.mjs`。单独查看预检元数据时，运行 `node apps/desktop_electron/scripts/rc-identity-preflight.mjs --describe installed` 或将 `installed` 换为 `portable`。

## 依赖关系

需要 Node.js，使用 Electron 源码中的身份投影和启动门禁；无需安装前端依赖或启动 Electron。

## 数据与状态

测试只读包描述和源码，不打开旧版用户配置或业务数据。RC 描述仍禁止构建，不能作为可安装制品的证据。

## 测试与修改

修改历史身份契约时验证旧包身份判定、RC 身份对和异常身份拒绝。旧 Electron 启动入口及其启动顺序由冻结的 `nc-v1` 保留。

## 生成与清理

测试不生成安装包、缓存、运行数据或需要清理的报告。

## 相关文档

参见 [构建与发布](../../docs/release/BUILD_AND_RELEASE.md)、[质量门禁](../quality/README.md)
和[测试/脚本生命周期规范](../../docs/development/TEST_SCRIPT_LIFECYCLE.md)。
