# Phase UI-2 设备管理迁移

状态 **PARTIAL**。基线为 UI-1 的 `552ca911`。

| 验收项 | 状态 | 证据 |
| --- | --- | --- |
| 设备工作区布局 | PASS | 分组栏可收缩，从 200 px 收缩到 44 px。表格获得 156 px，分组筛选保持，展开与收缩不会重新请求列表。主操作、常用操作与批量操作分组。 |
| Electron 列表与设备右栏 | PASS | 在 1920×1080 与 2560×1440 上读取隔离副本的设备列表，验证分组布局、表格宽度、设备右栏打开和关闭。截图见 Workspace `reports/tests/ui-2/device-workspace-*.png`。 |
| 代码与契约回归 | PASS | Vue TypeScript、Renderer 构建、设备页 51 项、Python 设备 API、分类、连接、档案和导入导出 174 项。定向测试在隔离 fixture 中执行。 |
| 新增、搜索与编辑 | PASS | 在 Electron 使用隔离验收副本新建测试设备，按名称搜索并改名，列表返回保存结果。 |
| 删除保护 | PASS | Electron 删除确认后展示正式后端拒绝原因。后端要求外部历史证据完整，测试设备仍在隔离副本中。 |
| 资产物理删除策略 | PASS | 既定契约规定 `can_delete=false`。表格、行菜单和批量工具栏显示删除限制，无需请求删除令牌。Electron 核对提示和记录保留。工作状态仍可通过既有操作修改。 |
| SSH 和 Telnet 凭据 | PARTIAL | Electron 在隔离测试资产保存两类凭据，重开编辑默认隐藏，逐项显式查看后核对值一致。匿名查看限制由 API 回归覆盖。设备数据库凭据采用现有存储路径，DPAPI 不属于该设备字段的存储契约。 |
| 分组与移动 | PARTIAL | Electron 新建测试分组并经批量移动入口移动一台测试资产，核对成功统计与设备 UUID。多设备和部分失败仍待实机验收。 |
| SSH 与 Telnet 连接测试 | PASS | 正式 Electron 会话通过现有 API 提交连接测试，两个本机虚拟设备由真实 Worker 返回 SSH `ok`、Telnet `telnet_ok`。另有认证失败、连接拒绝和超时结果。 |
| SSH 与 Telnet 控制台 | PARTIAL | 正式 Electron 连接两种本机网络 fixture。服务端确认认证成功、收到终端输入及关闭连接。SSH 验证了对端断开，Telnet 验证了关闭终端标签后释放连接。设备切换下的重连和输出逐项核验待补。 |
| CSV 导入 | PARTIAL | Electron 会话使用正式模板预览和确认，实际任务导入一条隔离测试记录并从列表 API 读回。重复主地址的两行均识别为冲突。原生文件选择到结果下载尚待逐项验证。 |
| CSV 导出任务与下载 | PASS | Electron 会话下选中、筛选结果和模板导出均实际完成。选中设备文件下载与任务字节数、SHA-256 一致。通过原生保存对话框导出的文件包含 1 台选中测试设备，密码列为空。 |
| CSV 批量更新 | PASS | Electron 文件输入接收测试 CSV，界面预览并确认更新，通过编辑资料 API 核对原 UUID 上的更新结果。设备导入当前契约接收 CSV，Excel 工作簿导入未提供。 |
| 多设备操作 | PARTIAL | 两台测试设备移动至验收分组并保存建设阶段。连接及健康检查返回 1 台连接成功、1 台失败。批量详情刷新返回 1 台部分成功和 1 台失败，各结果与目标 UUID 一致。原生界面操作组合仍待补。 |
| 其余设备业务实机验收 | PARTIAL | 分组、分类、凭据、连接测试、控制台、批量与文件操作继续使用既有入口和 API。待逐项完成 Electron 实机验收。 |

设备 UUID 和业务数据模型沿用既有契约。正式产品与原始开发数据未写入，数据库删除数为 0。

本轮定向 Python 177 项、Renderer 56 项、Electron 5 项通过，Renderer 和 Electron TypeScript 及修改范围 ESLint 通过。删除限制截图位于 Workspace 的 `reports/tests/ui-2/deletion-policy-*.png`。
