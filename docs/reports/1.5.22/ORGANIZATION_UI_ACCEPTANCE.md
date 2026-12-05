# 组织结构 UI 验收

视觉基准：用户提供的“杭州地铁9号线组织结构管理界面.png”。实现沿用 NetConsole 现有暗色设计系统，不复制图片中的演示数据。

## 对照项

| 项目 | 实现 |
| --- | --- |
| 顶部 | 线路统计、搜索、刷新、新增节点、批量操作和组织设置 |
| 左栏 | 分组组织树、数量、展开/折叠、右键菜单、AP 资源、未关联设备 |
| 中栏 | 设备列表、节点信息、工程属性、关联关系、变更历史五页签；筛选、分页、列设置 |
| 第三栏 | 独立网格列，可展开、收起、关闭，内容独立滚动；不再覆盖中央表格 |
| 右键菜单 | Teleport 到 body、不透明背景、视口防溢出、Esc/外部点击关闭 |
| 基础资料 | 不再嵌入组织结构页面；通过独立路由打开对应静态资料 Tab |

## 分辨率

真实 Electron 使用 `D:\NetConsoleData-dev` 只读展示和删除预检，结果如下：

| 场景 | 结果 | 证据 |
| --- | --- | --- |
| 2560×1440 节点工作台 | PASS，三栏无覆盖、五页签和设备表完整 | `D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204\after-2560x1440-node-903-v2.png` |
| 1920×1080 节点工作台 | PASS，顶部动作、组织树、中央表格和右栏均可见 | `D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204\after-1920x1080-node-903.png` |
| 1920×1080 工程属性 | PASS，建设阶段、参与调试和批量编辑入口可见 | `D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204\after-1920x1080-engineering.png` |
| 922 车辆段右键菜单 | PASS，包含批量工程属性、合并和删除 | `D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204\depot-context-menu.png` |
| 922 删除预检 | PASS，显示 `REQUIRES_MERGE`、设备名、档案和调整归属 | `D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204\depot-delete-preflight-1920x1080.png` |

改造前、目标参考与改造后证据统一位于：

`D:\study\NetConsole-Workspace\reports\tests\organization-workbench-20261204`

此前同分支基础资料/组织结构双分辨率证据位于：

`D:\study\NetConsole-Workspace\reports\tests\ui-org-structure\organization-integration-20261204`

当前状态：PASS。Kiteline CDP 9339 与 Kiteline 可执行体在本机不可用，因此使用真实 Electron 原生窗口操作与截图完成验收；未启动替代浏览器。

## 2026-12-05 AP 自动归属复验

本轮在源码 Electron、`D:\NetConsoleData-dev`、`hzdt-09`、业务数据只读回放模式下复验组织结构车站工作台；启动契约会更新开发配置、日志和 SQLite WAL/SHM 运行附件，不等同于整个数据根零写入：

| 场景 | 结果 | 证据 |
| --- | --- | --- |
| 2560×1392 车站工作台 | PASS，兴盛路站 29 台 AP 均显示物理站点 | `D:\study\NetConsole-Workspace\reports\tests\organization-station-affiliation-20261205\01-station-workspace-2560x1392.png` |
| 1920×1080 车站工作台 | PASS，无页面横向溢出，列表与状态列无覆盖 | `D:\study\NetConsole-Workspace\reports\tests\organization-station-affiliation-20261205\02-station-workspace-1920x1080.png` |
| AP 详情与工程归属 | PASS，物理接入路径已确认，方向与区间仍明确待配置 | `D:\study\NetConsole-Workspace\reports\tests\organization-station-affiliation-20261205\03-ap-detail-1920x1080.png` |

机器可读结果见同目录 `acceptance.json`：`station_rows=29`、`confirmed_labels=29`、`unassigned_labels=0`、`section_unconfigured=29`、`page_overflow=0`。
