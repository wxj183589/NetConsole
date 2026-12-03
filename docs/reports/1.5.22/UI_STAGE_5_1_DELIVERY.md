# NetConsole 1.5.22 UI Stage 5.1 交付报告

## 范围与结论

本轮交付聚焦设备管理、设备档案维护、控制台应用标签、二级导航浮层和统一文件管理。实现沿用现有 Vue、Electron、FastAPI、Repository、组织结构关系和 Export Process，没有建立第二套设备或工程关系数据。

当前结论：

- 设备档案单台维护、跨页多选、批量预览、逐设备执行、失败项重试和审计主链：`PASS`；完整字段范围为 `PARTIAL`，独立工作状态、线路和建设项目尚无可复用写入 Authority，型号/序列号保持采集事实只读。
- 设备物理删除的令牌确认、事务执行、历史保留和跨窗口库存事件：`PASS`（仅隔离数据库自动验证）。
- 设备管理、设备档案、组织结构之间的关系写入：`PASS`（复用稳定 ID 与现有关系仓储）。
- 真实 Electron 双分辨率页面、浮动详情、文件管理和导航：`PASS`；没有对真实设备或真实开发数据执行写操作。
- 文件管理远程写能力：既有 Terminal SFTP 契约支持上传、删除、重命名、移动和远程新建目录；本轮复用该契约，但没有对真实设备执行写操作，实机状态为 `NOT RUN`。
- 真实设备上传/下载、安装包 GUI 安装、升级和卸载：自动化不能替代，按最终制品报告分别记录。

## 页面职责

| 页面 | 本轮职责 | 不承担的职责 |
| --- | --- | --- |
| 设备管理 | 日常运维列表、连接状态、详情、编辑、控制台、文件与删除入口 | 不堆叠完整采集事实和全部工程属性 |
| 设备档案 | 完整基础资料、采集事实、工程属性、工程关系、单台与批量维护、审计结果 | 不创建独立工程关系事实源 |
| 组织结构 | 线路/站点/区间/工程节点和设备关系 Authority | 不接受设备档案绕过关系服务直接写表 |
| 控制台 | 多设备应用标签、终端会话与既有授权连接 | 不因新建标签绕过授权或自动连接 |
| 文件管理 | 受支持设备资源、本地受管目录、只读远程目录、下载任务和历史 | 不暴露任意本机路径，不虚构远程写能力 |

## 设备管理字段

默认列表保持日常运维字段：

- 选择列；
- 设备名称；
- 管理 IP；
- 厂商；
- 设备类型；
- 连接状态；
- 操作。

高级资料进入设备档案或右侧浮动详情。分组范围由左侧真实设备分组树控制，不再提供重复的“全部分组”顶部筛选。

## 设备档案字段

| 分组 | 字段 | 维护规则 |
| --- | --- | --- |
| 基础资料 | 设备名称、系统名称、管理 IP、备用地址、MAC、厂商、大类、子类、登录协议、备注 | 字段级 PATCH；地址/MAC 等继续由后端做格式、局点和唯一性校验 |
| 采集事实 | 型号、序列号、系统版本、最后采集时间、采集状态 | 型号和序列号保持采集只读，维护 API 返回 `NOT_SUPPORTED`，不覆盖事实快照 |
| 工程属性 | 建设阶段、工作范围状态、工作状态说明、安装位置、工程关联 | 只修改显式启用字段；空表单不清除旧值 |
| 工程关系 | 站点、区间、工程节点、工程服务站点 | 使用现有组织结构稳定 ID；站点与工程节点遵循现有互斥规则；工程服务站点仅适用于 AC |
| 暂无通用 Authority | 所属线路、建设项目 | 显示明确原因并返回 `NOT_SUPPORTED`，不创建自由文本或第二套关系 |

`work_scope_status` 在 UI 中统一解释为“参与收集/不参与收集”；`last_collect_status` 单独显示为采集状态，避免把两种状态混为“工作状态”。

## 单台与批量维护

新增正式端点：

- `GET /devices/maintenance-options`
- `GET /devices/{uuid}/edit-profile`
- `PATCH /devices/{uuid}/maintenance`
- `POST /devices/batch-maintenance/preview`
- `POST /devices/batch-maintenance/execute`
- `POST /devices/batch-maintenance/{batch_id}/retry`
- `GET /devices/batch-maintenance/{batch_id}`
- `POST /devices/batch-maintenance/{batch_id}/export`

执行语义：

1. 列表选择按设备 UUID 保存在页面状态中，跨分页继续保留；清空选择为显式操作。
2. 每个批量字段都有独立启用开关，未启用字段不会发送，空值不会隐式覆盖。
3. 预览冻结设备、字段差异和 `base_revision`；执行要求显式确认。
4. 每台设备使用独立 `BEGIN IMMEDIATE` 事务，设备字段和工程关系在同一事务内写入。
5. revision 变化返回冲突；局点不一致失败关闭。
6. 每台结果独立记录成功、失败或跳过；成功项不会被重放，失败项可单独重试。
7. `device_maintenance_batch` 保存批次状态，`device_maintenance_audit` 保存不可变逐设备前后值和失败原因。
8. 结果导出使用标准 Export Job、Artifact 和用户授权 Save As，不在 Renderer 直接生成 Blob 文件。

## 数据同步与请求边界

- 维护成功后刷新当前档案详情和列表，并通过 `netconsole:device-inventory-changed` 通知同一应用的其他窗口。
- 库存事件携带局点和 UUID；其他局点忽略事件，防止 A/B 局点串写。
- 列表加载使用 generation 防护，删除或切换局点后的迟到响应不会重新显示旧设备。
- 打开/关闭详情只请求详情，不改变列表查询 key；不会因详情面板状态重复请求设备列表。
- 组织关系修改进入现有 Rail Relationship Repository，不直接绕过业务契约写数据库。

## 设备物理删除

删除确认令牌绑定局点、UUID 集合、设备 revision 和 TTL。执行使用事务物理删除当前设备主体、凭据、有效分组、当前运行状态和失效实时关系；历史任务、任务日志、配置备份/差异和审计身份快照继续保留。

单台和批量删除返回逐设备结果，并对重复提交保持幂等。所有破坏性验证只在 `RuntimeMode.TEST` 的合成数据库中执行；没有对 `D:\NetConsoleData` 或 `D:\NetConsoleData-dev` 执行删除。

## 控制台与二级导航

- 业务页控制台入口统一调用现有 Workspace/Tab Store，新建并激活按 `site_id + device_uuid` 区分的应用标签。
- 设备 UUID、名称、管理 IP 和协议作为非秘密路由上下文传递；凭据和授权仍由原连接契约处理。
- 关闭控制台标签恢复来源业务标签，原筛选、分页和组件状态保留。
- 顶部“新建会话”、终端“清屏/搜索终端/上一个/下一个”和 SFTP“新建文件夹”入口已移除；重连、分屏、日志、SFTP、文件管理、会话记录、导出、设置和终端切换保留。
- 二级导航浮层只保留模块标题、关闭按钮和二级菜单；搜索、最近访问和收藏星标已移除。

## 布局

- 默认双栏：左侧真实业务资源/设备分组，中间工作区占满剩余宽度。
- 详情默认关闭，并以右侧浮动面板覆盖中间区；支持关闭和调整宽度，不保留空白第三栏。
- 设备管理与设备档案在 1920x1080 和 2560x1440 下使用完整可用宽度，表格列按容器伸缩，操作列固定在右侧。
- 文件管理为“左侧资源导航 + 远程设备目录（左）+ 本地受管目录（右）+ 按需右侧浮动详情”。

## Electron 证据

改造前证据：

- `D:\study\NetConsole-Workspace\reports\tests\ui-stage5-device-workbench\device-management-current.png`
- `D:\study\NetConsole-Workspace\reports\tests\ui-stage5-device-workbench\electron-current.png`

本轮真实 Electron + Vite HMR 证据位于：

`D:\study\NetConsole-Workspace\reports\tests\netconsole-1.5.22-ui`

其中包括设备档案、跨页选择、批量弹窗、单台编辑、浮动详情、文件管理、二级导航和控制台标签的 1920x1080 / 2560x1440 截图。深色主题最终证据包括：

- `device-archive-dark-1920x1080.png`
- `device-archive-dark-2560x1440.png`
- `file-manager-dark-1920x1080.png`
- `file-manager-dark-2560x1440.png`
- `console-dark-1920x1080.png`
- `console-dark-2560x1440.png`

预览使用 `D:\NetConsoleData-dev`。设备档案编辑和批量维护没有点击保存；真实设备没有执行命令、SFTP 或配置写入。控制台点击会按现有产品契约创建/恢复终端运行态，因此真实开发数据根新增或更新了合成设备的 terminal recording 元数据，详见数据影响。

## 自动验证

| 验证 | 结果 |
| --- | --- |
| 设备/API/关系/删除/Export/版本组合 | `210 passed` |
| Renderer 全量 | `238 files / 1747 tests` |
| Electron 全量 | `43 files / 345 tests` |
| Renderer typecheck + production build | `PASS` |
| Electron typecheck + Main/Preload/Renderer build | `PASS` |
| Workspace Layout | `PASS` |
| 修改范围 Ruff / production `py_compile` | `PASS` |
| Changelog sync / `git diff --check` | `PASS` |
| `showDeletionPolicy` 未定义引用 | 源码与测试无残留 |

最终 Full Gate、Installer、Portable、SHA-256、产品 Commit/Push 和 DevStatus 结果在最终 Git/制品交付报告中记录。

## 已知边界

- 文件管理的设备侧写能力复用既有 Terminal SFTP 契约；真实设备上传、删除、重命名、移动和新建目录均未获本轮写入授权，状态为 `NOT RUN`。
- 设备工作区内本地目录的直接重命名/删除没有对应后端写接口；原 File Workspace 的任务型重命名与校验删除能力仍保留。
- 线路和建设项目没有当前通用可写 Authority，设备档案明确拒绝通用批量写入。
- 当前模型没有独立的“正常/待调试/暂停/退役”工作状态 Authority；现有 `work_scope_status` 仅表示是否参与收集，未混用或新增第二套自由文本状态。
- 批次审计已保存字段尝试、设备字段前后值和逐设备结果；工程关系的完整前后历史由现有关系历史表保存，尚未聚合进单个批次审计查询视图。
- 真实 H3C/SFTP 写操作、正式 Installer GUI 安装/升级/卸载和跨机器验收不能由源码自动测试代替。

## 数据影响

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
DEV_REAL_DATA_MODIFIED=1
REAL_DEVICE_CONFIG_WRITES=0
```

`DEV_REAL_DATA_MODIFIED=1` 的可确认内容：保存深色主题偏好，并由 `POST /api/terminal/sessions` 创建/恢复合成设备终端运行态。`test-ac1` 会话 `1f14f0530d2b468fab4ce7c5317d1001` 的 recording metadata 位于真实开发数据根，状态为连接超时，`command_count=0`、`output_bytes=0`。同批验收还观察到 `test-sw` 和“无线控制器1-1期”的 recording 记录。未执行命令、文件传输或设备配置，也未清理这些开发验收记录。
