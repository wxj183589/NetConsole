# 文件管理统一工作台

`/file-manager` 是唯一导航入口，统一承载设备文件、本地受管目录和传输记录。`/device-files` 与 `/file-management` 仅保留兼容跳转，原有深链参数会传递到统一工作台。

默认文件工作区左侧为当前设备的远程目录，右侧为本地受管目录。切换设备只更新远程会话，不重置本地路径；上传方向固定为本地到设备，下载方向固定为设备到本地。设备 UUID 深链直接打开该设备的 SFTP 工作区。

左侧设备资源树只使用 `listRemoteDevices` 返回的 `group_id`、`group_name`、`device_type` 和 `file_download_supported`。分组点击只在已加载清单中筛选，不额外请求设备接口；设备点击把稳定 device UUID 交给 SFTP 工作区。文件详情与最近传输任务使用默认隐藏的右侧浮动面板，不压缩双栏。

本地文件资源保留局点下载和本机文件服务的受管目录能力。Explorer 入口将目录引用交给 Backend 签发一次性动作，Electron Main 消费动作。Backend 执行时重新检查当前局点、服务根、普通目录类型及重解析点。

统一工作台同时保留两条既有安全契约：只读设备下载由 Python File Service/Job 管理，不提供上传、删除、重命名、移动或远程建目录；双向 SFTP 工作区复用控制台的受管会话、权限校验和传输任务，不新增协议或绕过授权。配置采集中心与设备诊断下载页保持独立业务路由。

选择设备会断开旧会话、清空远程状态并加载该设备专属真实下载目录。“MESH 日志”只更新当前目录的勾选状态，统一由“下载选中”创建单并发队列。任务完成即已落盘，页面刷新左侧列表；打开文件和所在目录使用 Electron Desktop Bridge 的一次性 opaque 动作，不提供二次“保存”。

目录和文件目标由 Backend 消费一次性动作后完成受控路径校验，真正的系统打开由 Electron Main 使用 `shell.openPath` 执行。页面请求期间禁止重复触发；Windows 未把资源管理器切到前台时，由 Electron 最小化仍保持焦点的 NetConsole 窗口作为可见性兜底。

主要入口为 `FileManagementView.vue`、模型和 i18n 文件。修改下载状态或路径展示时运行本目录测试，确认没有把运行数据写入源码目录。

首屏能力状态完成后即移除页面级 loading；本地目录、设备列表、下载队列和远程目录分别使用
`localLoading`、`deviceLoading`、`queueLoading`、`remoteLoading`。首次队列只取 20 条且不阻塞设备选择。

## 能力边界

| 区域 | 能力 | 状态 |
| --- | --- | --- |
| 设备文件工作区的本地目录 | 浏览、搜索、排序、多选、新建目录、作为上传来源和下载目标 | SUPPORTED |
| 设备文件工作区的本地目录 | 直接重命名、直接删除 | NOT_SUPPORTED；当前 `listLocalFiles` 契约没有对应写接口，不展示伪操作 |
| 本地与服务目录工作区 | 通过既有 File Workspace Task 执行重命名、校验后删除等受管操作 | SUPPORTED |
| 远程设备目录 | 现有 Terminal SFTP 会话授权范围内的操作 | SUPPORTED，能力取决于协议、权限和 Feature Gate |
| 任意本机路径浏览 | 自动暴露受管根以外路径 | NOT_SUPPORTED |

SFTP 连接成功后显示 Backend 返回的原始目标角色、地址和跳板入口，不展示本地随机转发端口。
失败时按候选路径展示脱敏摘要；Renderer 不自行推断主备或隧道选择。
连接期间状态栏提示单条路径最多等待 5 秒，并说明失败后会自动尝试下一路径。
