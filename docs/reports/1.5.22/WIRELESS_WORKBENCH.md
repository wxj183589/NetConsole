# NetConsole 1.5.22 无线管理工作台验证

状态为 PARTIAL。版本保持 1.5.22。

| 验证 | 结果 |
| --- | --- |
| WX5540H-HCL 回显 | PASS。覆盖提示符、中文、未配置项、多型号、MAC、名称、混合成员、N/A、规则、空输出、截断和超时状态 |
| AC 与 AP 关联 | PASS。隔离数据库覆盖按 AC 读取、失败保留快照、迟到结果、MAC 和名称匹配、分页前过滤、详情与筛选导出 |
| 源码 Electron | PASS。隔离测试根和 Vite HMR，验证单一入口、动态分组、型号、描述、分组查询、浮动详情和刷新恢复。关闭详情时观测到 0 次 AP 列表请求。在 1920×1080 和 2560×1440 Renderer 视口截取深色截图 |
| 模拟器实时运行 | PARTIAL。192.168.56.2 的 TCP 22/23 可达。隔离运行时拒绝打开长期开发数据根来复用连接记录，未发送命令。产品内登录和在线 FIT-AP 更新仍待验证 |
| Feega 与 Kiteline | NOT AVAILABLE。当前环境没有可用入口，截图直接保存自源码 Electron |
| 多 AC 多窗口 GUI | PARTIAL。隔离测试验证 AC 边界，GUI 使用一个隔离演示 AC |

改动跨越 AC 命令登记、FIT-AP Worker、查询 DTO、筛选导出与 Renderer 导航，兼容旧深链和已有 SQLite 结构。AP Group 是按局点和 AC 隔离的文件投影。结果不会写入 AP Identity、SQLite 表或原始日志。实际设备命令只在用户点击已有资源更新时进入受控采集。

双尺寸截图见 Workspace 的 `reports/tests/wireless-workbench-20261204`。生产数据修改、生产设备写入和数据库删除均为 0。

定向 Python 回归和文档检查 285 项通过。Renderer 78 项通过，生产构建通过。架构守卫 12/12 通过，命令审计未发现遗漏，Ruff 和 Git diff 检查通过。
