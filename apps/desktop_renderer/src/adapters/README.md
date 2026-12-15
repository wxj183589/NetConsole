# Renderer 适配层

本目录保存 Renderer 在浏览器、Electron 和测试环境之间的轻量适配实现。适配层只转换运行环境能力和调用契约，不直接访问 SQLite、设备或 Python 业务服务。

修改后运行对应的 Renderer 单测、类型检查和构建；新增环境分支时保持 Browser 与 Electron 的行为契约一致。
