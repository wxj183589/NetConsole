# 组织结构工作台验收

源码 Electron 使用隔离测试库和实际产品 API。截图及交互证据位于 Workspace `reports/tests/ui-org-structure/`。桌面截图使用 1920×1080 与 2560×1440 的 Renderer 视口。

隔离 Electron 的基础资料写入守卫继续生效。节点及关系写入通过隔离数据库定向测试验证，GUI 写入验收以守卫允许的专用测试环境为前提。
