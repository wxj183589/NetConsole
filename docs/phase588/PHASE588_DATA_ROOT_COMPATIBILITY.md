# Phase 5.8.8 数据目录兼容性

## 启动行为

- 启动扫描跳过 `sites/` 下的普通文件。压缩包、备份、文本、JSON 和日志原位保留。符号链接、重解析点和特殊文件仍会被拒绝。
- 已有 Registry 时，局点列表仅使用持久登记，未登记目录与其中的文件原位保留。缺少 Registry 的历史数据根沿用 legacy 注册入口，启动侧仅将验证过的历史设备库纳入补登记。
- 活动局点无效时，Electron 列出通过只读设备库完整性和作用域校验的已登记候选。需要用户选择才启动候选。Backend 复验目标并完成安全初始化后，才写入活动局点引用。无候选或者配置、Registry 自身不安全时，恢复窗口提供打开当前数据目录。
- 设备数据库路径与 WAL/SHM 仍拒绝符号链接及重解析点。数据库损坏、缺失业务表和已有分组作用域明显不匹配的目标失败关闭。没有作用域证据的历史库继续依赖 Registry 路径和既有 schema 门禁。
- 写入限于本任务显式选择产生的活动局点引用及既有启动初始化流程。数据库 schema 无新增定义，未增加导入、覆盖或清理操作。

## 变更影响

| 影响 | 结论 |
| --- | --- |
| 风险等级 | L4，DataRoot、Site Registry、Backend 启动和 Electron 错误协议 |
| 局点引用写入 | 既有应用配置原子替换。局点候选的错误事件仅传稳定 ID 和显示名称 |
| 消费者 | 安装数据根验证、桌面启动、Site API/托盘、设备与任务局点上下文。设备或任务的数据解析及导出入口沿用原路径 |
| 启动兼容 | 保留持久 Registry、历史 app.json、稳定 Site ID 与物理目录名分离、现有授权切换和生产 schema 门禁 |
| 并行集成 | Electron Main 恢复修改只涉及首次启动，连接和浏览器动作仍走各自原有入口。集成提交需重新执行完整 Functional Gate |

## 验证

| 项目 | 结果 |
| --- | --- |
| Python 定向回归 | PASS，222 通过，1 跳过 |
| Electron Backend Manager Vitest | PASS，27 通过 |
| Electron Main typecheck / build | PASS |
| Renderer build | PASS |
| 源码 Electron，合成数据根有效 Active Site | PASS，真实 ZIP 文件 `hz110.zip` 与其他用户文件保留，应用使用登记局点正常进入 |
| 源码 Electron，合成数据根失效 Active Site | PASS，模拟提交原生局点选择结果，真实 Backend 重启后生效 |
| 源码 Electron，合成数据根无可用候选 | PASS，只提供取消、打开数据目录，未创建设备数据库 |
| Windows 原生对话框人工操作 | NOT VERIFIED，Electron Main 接收模拟的对话框返回值 |
| 安装态与真实局点 | NOT RUN |

源码 Electron 首次验收完成启动和切换后，退出等待超时。复验通过 Electron 立即退出收尾，并独立检查仅本任务启动的进程。验收使用 Workspace 内独立的合成 DEVELOPMENT 根。原始 ZIP 和未登记目录保留，生产与真实开发根均未使用。 `PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。
