# 组织结构工作台测试记录

日期：2026-12-04
分支：`codex-A/organization-workbench`

## 验证范围

本轮覆盖组织结构投影、工程属性关系维护、基础资料重命名同步、站名历史、批量部分失败、稳定工程关系、组织结构 Vue 页面、七 Tab 基础资料职责边界和基础资料编辑闭环。Renderer 构建包含 `vue-tsc` 与 Vite production build。

职责收口专项断言包括：

- 旧 `trains`、`relations` 查询参数回落基础资料总览；
- 基础资料启动、手工刷新和轮询不调用列车、车载 MR、关联运行状态接口；
- 兼容接口可显式读取且不删除历史数据；
- 轨旁 AP 静态表不显示 FIT-AP 在线、光功率、Mesh 或 Online MR 运行态；
- 组织结构保留列车节点、MR-CT/MR-CW 设备入口和关系编辑器；
- 建设阶段、参与调试只通过设备—项目工程关系维护，参与收集契约不变；
- 一个设备可保留多个合法设备—项目关系及各自工程属性，不把阶段强制写入节点或设备主表。

## 自动化结果

| 检查 | 结果 | 本轮证据 |
| --- | --- | --- |
| Renderer 定向测试 | PASS | 4 个测试文件，66 个测试通过 |
| Python 定向测试 | PASS | 101 个测试通过；2 条既有弃用警告 |
| Renderer 全量回归 | PASS | 242 个测试文件，1762 个测试通过 |
| Renderer 类型检查与构建 | PASS | `vue-tsc` 与 Vite build 通过；仅有既有 `::highlight` 和 chunk size 警告 |
| Ruff | PASS | 修改范围检查通过 |
| Architecture gate | PASS | 12/12，通过且无 waiver |
| Main contract smoke | PASS | 12 个测试通过；3 条既有弃用警告 |
| Workspace layout | PASS | `python -m scripts.check_workspace_layout` 通过 |

## Electron 实际验收

使用隔离测试根启动源码 Electron，分别在 1920×1080 与 2560×1440 验证组织结构和基础资料。隔离运行使用 Renderer 5174、Backend 8001、CDP 9225；验收结束后端口均已关闭，隔离测试根已按任务生命周期回收。

| 场景 | 1920×1080 | 2560×1440 | 结论 |
| --- | --- | --- | --- |
| 基础资料总览 | PASS | PASS | 仅保留七个静态资料 Tab，无空白残留 |
| 轨旁 AP 基础资料 | PASS | PASS | 不显示建设阶段编辑及 Mesh、Online MR、当前 AP 等动态字段 |
| 组织结构列车节点 | PASS | PASS | 列车节点与 MR 工程关系入口仍在组织结构中 |
| 旧 `?tab=trains`、`?tab=relations` | PASS | PASS | 均回落基础资料总览，不保留重复业务入口 |
| 请求与页面错误 | PASS | PASS | 未发现被禁止的动态接口请求或页面错误 |
| 页面布局 | PASS | PASS | 无横向溢出，右侧工程资料面板保持静态职责 |

验收证据位于：

`D:\study\NetConsole-Workspace\reports\tests\ui-org-structure\organization-integration-20261204`

其中 `after-*.png` 为本轮改造后双分辨率截图，`after-acceptance.json` 为操作与断言记录；同目录已有的 `02-embedded-ap-context-1920.png`、`03-legacy-base-data-refresh-1920.png` 用作改造前对照。

## 未验证边界

- 真实开发数据 `D:\NetConsoleData-dev`：NOT VERIFIED，本轮未读取、复制或修改；
- 真实设备采集及 Worker 联调：NOT VERIFIED；
- 安装包与安装态 smoke：NOT VERIFIED；
- 生产数据 `D:\NetConsoleData`：未访问、未修改；
- Kiteline 手机端图文报告：NOT PUBLISHED，当前主机缺少 Kiteline 可执行文件；本地截图与 JSON 证据完整保留。

本轮没有物理删除列车、MR、Mesh、Online MR、AP 运行数据、历史记录或数据库字段，也没有修改生产数据。
