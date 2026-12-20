# NC Dev MCP 开发验证

当前切片只开启本机 stdio 进程与两个工具。与生产后端、Electron 启动、系统浏览器及 CB 配置分离。必须显式带 `--stdio`；不监听端口、不扫描进程、无文件/命令/SQL/JavaScript 通用工具。命令和脚本路径由本地操作者固定，不提供给工具作为参数。

- `nc_dev_get_build`：查询本工作树的完整 Git SHA、分支、Electron 源码版本。不是运行实例信息，不读取仓库凭据。
- `nc_dev_list_instances`：仅报告该会话自己启动的实例；第一切片尚未开放启动/附接，返回空并显式标记 GUI 未验证。

使用单独的开发工具环境安装 `scripts/dev/nc-dev-mcp-requirements.txt`，再以该环境的 Python 从工作树运行：

```text
python scripts/dev/nc_dev_mcp.py --stdio
python -m pytest tests/quality/test_nc_dev_mcp.py
```

[MCP Python SDK 的 stdio 配置和真实客户端](https://py.sdk.modelcontextprotocol.io/client/transports/#stdio)适用于本地调用。不开通网络服务，不修改全局 Codex 配置。配置检查只证明源码脚本和依赖不在正式构建输入；安装包仍需另验。

下一步使用已存在的 [Playwright Electron 窗口能力](https://playwright.dev/docs/api/class-electronapplication)和项目受控开发入口，绑定单次运行和子进程；授权开发窗口之外不可观察或操作。GUI 验收须见真实窗口并核验 Backend ready，截图只能取自本实例，随后定位和操作语义组件并验证退出。两处长期业务数据根不作为 T 通道的测试或证据目录。

## 本地优先，远程预留

工具能力只实现于 `nc_dev_capabilities.py`，不导入 SDK、网络或产品运行时。`nc_dev_mcp.py` 只适配本机 stdio；不支持 `--http`，不配置监听地址、持久服务、测试机代理或 WireGuard。后续窗口、日志及诊断能力也只实现一次，统一在能力层做实例隔离、输出限长和脱敏。

仅在另行启用后，远程测试机才考虑独立的 Streamable HTTP 适配。准入默认关闭；显式绑定获准 VPN 地址，使用隔离的短期随机令牌和加密传输；只读默认，界面操作单列授权，支持撤销和最少审计。状态结构化、日志可分页增量、截图按需缩略，不持续传桌面或上传数据库和整份日志。不要求现场机安装 Codex 或运行模型；正式安装版不启用此适配。不内置 VPN、账号中心或中转。上述远程能力未实现、未开放、不影响 RC1。
