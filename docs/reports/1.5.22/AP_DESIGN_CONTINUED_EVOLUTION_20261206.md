# AP 布点设计持续演进验收记录（2026-12-06）

状态：**PARTIAL**。分支 `codex-A/ap-engineering-interval-association-20261206`，代码提交 `e084e174`、`64e6c635`、`ae3f166d`、`b6549613`。本轮不处理打印，不修改真实业务库。

## 第一批：公里标、弹窗及辅助轨道基础

- 上行公里标文本下移 10px，轨道和 AP 工程位置保持不变；曲线数据表移除无资料的曲线编号列，旧格式粘贴仍可读取。
- AP 点位弹窗采用约 88vw、最大 1800px、最大 82vh；表格独立滚动。
- 辅助线路模型支持接轨方式、方向及公里标；只有接轨资料完整且公里标体系一致时，才投影到正线。真实 V2 缺少已确认接轨资料，因此本轮真实图中的存车线、折返线为 0 条，真实绘制验收仍待资料。
- 首批验证记录：Renderer 27/27、Python 10/10、TypeScript、Ruff；真实 Electron 双视口及点位弹窗见 Workspace `reports/tests/ap-engineering-interval-association-20261206/batch1-*`。

## 第二批：存车线、折返线与出入线

- 已确认辅助轨道上的 AP 按该轨道独立里程投影；CAD 图中部空间随辅助轨道数量增加，标签分排，图层开关同步生效。车站聚焦仅展示完整落在可见工程范围内的已确认轨道。
- 出入线记录新增可选上下行方向，工作簿往返保存方向、公里标前缀和接轨资料。相同接轨对象、工程区域及站端/场段端名称下，只有上下行各一条且工程起止里程、前缀、投影资料完整时，才复用 CAD 双线组件。点位使用各自投影坐标，不按编号均分。
- 未成对的出入线保留原工程轴，明确列出缺少字段，并在下面展示只读 AP 清单。真实 V2 的车辆段入段线展示 9 个设计 AP；双线图缺少上下行方向、接轨对象、工程区域。没有用这些 AP 推断另一条线或道岔。
- 双线出入线仅通过资料完整的定向用例验证，真实工程实例未具备前置资料，状态 `NOT VERIFIED`。

## 第三批：组织结构与区间对照

- AP CAD 图与组织结构双线图共用线性工程里程坐标函数；两套业务事实源仍独立。
- 组织结构区间详情增加上下行实际 AP、设计点位及数量差异，逐点标注设计关联状态。定向用例验证一个正式区间容纳两个实际 AP、一个设计点的情况。
- 真实开发数据在受检站点的双线图中实际 AP 数为 0，故真实实际/设计 AP 对照仍为 `NOT VERIFIED`；界面未伪造实际 AP。

## 第四批：工程属性浮动面板

- AP 工程属性复用 `NcFloatingWindow`，支持窗口内拖动、八边调整尺寸、关闭、再次打开以及按页面和窗口 ID 恢复位置尺寸；主图区不再为固定第三栏预留宽度。
- `NcFloatingWindow` 增加可选初始宽高和靠右位置，已有消费者保留原默认值。
- **未完成**：全局所有第三栏统一迁移、收起、停靠、移出 Electron 主窗口。主进程当前禁止 `window.open`；真正脱窗需要受管 `BrowserWindow`、受限 IPC、内容状态同步和多标签生命周期设计。本轮没有以 CSS 浮动冒充原生脱窗。

## 真实 Electron 只读验收

使用 `D:\NetConsoleData-dev` 的杭州地铁 9 号线二期 V2 草稿。测试仅浏览、筛选、打开详情，无保存或批量确认。以下截图均为正在运行的 Electron 页面，视口尺寸通过 Electron 调试连接设置；不是物理显示器切换。

| 场景 | 1920×1080 | 2560×1440 | 结果 |
| --- | --- | --- | --- |
| AP 全线 | `batch23-全部-1920x1080.png` | `batch23-全部-2560x1440.png` | 双轨、177 个正线 AP、9 个站框 |
| 康泰路聚焦 | `batch23-康泰路站-1920x1080.png` | `batch23-康泰路站-2560x1440.png` | 双轨、54 个 AP、3 个站框 |
| 组织结构 925/926/929/930 | `925/926/929/930-1920x1080.png` | `925/926/929/930-2560x1440.png` | 默认区间视图、上下行分开、当前站可见 |
| AP 工程属性浮动 | `batch4-floating-1920x1080.png` | `batch4-floating-2560x1440.png` | 打开、关闭、再次打开成功；主图区宽度分别为 1719/2359px |
| 出入线资料缺失 | — | `batch2-real-access-pending-2560x1440.png` | 9 个真实设计 AP 列表；双线图待完善 |

截图与操作 JSON 位于 `D:\study\NetConsole-Workspace\reports\tests\ap-engineering-interval-association-20261206\`。辅助接轨、出入线成对双线及真实实际 AP 差异的自动化用例使用最小构造数据，只证明对应代码路径；不能替代真实工程验收。

## 定向测试与风险

- Renderer 定向测试：5 个文件、73 项通过；后续出入线位置映射及待完善提示补充后，`RailApDesignConstructionPreview.test.ts` 8/8 通过。
- Python：`test_ap_design_workbook.py` 与 `test_ap_design_engineering.py` 共 23/23 通过；Ruff 通过。
- TypeScript `vue-tsc --noEmit`、Renderer Production Build、`git diff --check` 通过。Build 有既有 `::highlight` 和大包提示，退出码为 0。
- 未执行 Renderer、Python、Electron 全量测试和 Full Gate，遵守本轮增量验证要求。未触碰 Electron Main、Preload 或生产数据；共享浮动窗口只增加可选属性，并运行其原有及 Ground 消费者定向用例。
- 未覆盖风险：真实辅助接轨与双向出入线工程资料缺失；真实实际 AP 关联为空；原生脱窗及全局第三栏未实现。上述项目阻止本轮报告 `PASS`。

`PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0`；真实开发业务库未写入。原有未跟踪 `docs/reports/1.5.21/` 保留且未纳入提交。
