# AP 布点与组织结构车站聚焦完整性复核

日期：2026-12-06。基线：`github/main@642a1437673ec716efe873165a3b2fc76ab898cc`。验收数据根：`D:\NetConsoleData-dev`，本轮只读，采集禁用。打印不在本轮范围。

**结论：PARTIAL。** 两个页面的选站聚焦与双分辨率真实 Electron 展示已通过。组织结构中尚无正式物理区间，实际 AP 缺少可信的工程区间/里程关联，不能把工作簿推导的设计区间与设计点位认定为正式物理区间及实际上图 AP。

## 历史功能完整性矩阵

| 提交 | 历史能力 | 当前 main 源码入口及行为 | 本轮状态 |
| --- | --- | --- | --- |
| `7f9cc556` | AP 布点设计、组织结构关联 | `RailApDesignView.vue`、`railApDesign.ts`、`RailApDesignAssociation.vue` 仍接入；真实 V2 显示 190 点 | 已实现；关联后的实际上图仍受工程身份资料限制 |
| `fcf2c92a` | 车站双线 AP 布置 | `InfrastructureStationWorkbench.vue` 调用 `StationDualTrackApLayout.vue`，`stationDualTrackApPresentation.ts` 组装相邻站/区间 | 已实现；本轮修复选站默认入口和阅读尺度 |
| `ae8d0af7` | 正式区间回归契约 | 该提交只修改 `test_h3c_adapter.py`、`test_rail_relationship_application.py`，没有新的页面组件 | 回归契约保留；真实站点缺正式物理区间 |
| `01f269e1` | 工程工作台与版本模型 | `RailApDesignView.vue`、`RailApDesignAxis.vue` 与工程服务仍在；V2 工程预览可读取 | 已实现 |
| `d9448a1a` | 七阶段工程流程 | 该提交只登记批量表单输入解码边界；七阶段页面能力由其前序提交构成，当前 `RailApDesignView.vue` 仍保留 | 已实现；不能把该单个提交误记为整套流程实现 |
| `28eaa1a5` | 成果预览、独立草稿编辑、PDF | `RailApDesignConstructionPreview.vue`、`RailApDesignPrintReport.vue` 和版本对比仍接入；本轮未修改 PDF 数据链路 | 展示已复验；保存和原生另存沿用此前验收证据 |
| `5d6d94f9` | 真实 9 号线交付记录 | 该提交只更新 Phase 5 报告；真实工程数据由此前提交交付，当前 V2 读出 190 点 | 数据读取已复验；不把文档提交当数据实现 |
| `83b65564` | 工程图车站聚焦与尺度 | `RailApDesignConstructionPreview.vue` 按选站投影裁剪，`RailApDesignAxis.vue` 按工程里程定位 | 已实现；本轮补足显式 AP/站名标签与总览复位 |

## 问题分类与修复

| 分类 | 发现 | 处理 |
| --- | --- | --- |
| 已实现 | AP 设计页选站聚焦、全线入口、两条正线、辅助线、缩放控制和详情联动都在当前源码中 | 保留既有投影、数据源及版本逻辑 |
| 未接入 | 左侧组织结构选站后默认显示设备视图，需要手动进入区间图 | `InfrastructureStationWorkbench.vue` 选站默认进入区间视图；切站重新请求数据；手动切换后普通刷新保持所选视图 |
| 已回退 | 设计预览使用工程轴但未打开显式站名/AP 编号标签；全线复位没有清除水平滚动 | 打开标签，编号与公里标分层横排；恢复全线时滚动归零 |
| 未验收 | 正式物理区间、实际 AP 的可靠工程归属及其在线上图 | 不伪造。保留“设计派生区间”“未上图 AP”和实际/设计点位区别；待工程资料补全后再验收 |

`StationDualTrackApLayout.vue` 现在只绘制实际存在的相邻侧，930 仅显示 929–930。设计 AP 的横坐标以工程米数乘同一固定尺度计算，密集点位只在纵向分层，保持真实里程顺序与距离。上下行分为独立阅读带，当前站锚点显著标注并随站切换自动定位。`stationDualTrackApPresentation.ts` 向显示层传入区间里程边界；没有数据时不生成假 AP。

## 真实 Electron 验收

使用源码 Electron 和长期真实开发数据只读启动。证据目录：`D:\study\NetConsole-Workspace\reports\tests\ap-station-focus-main-20261206`。`electron-audit.json` 与 `ap-design-audit.json` 记录每次选站的视图、锚点、区间、上下行、点位数及滚动状态；同目录 PNG 是真实 Electron 截图。

| 站点 | 1920×1080 | 2560×1440 | 组织结构观察 |
| --- | --- | --- | --- |
| 925 兴元路站 | `925-1920x1080.png` | `925-2560x1440.png` | 924、925、926；46 个设计点；当前资料中 925 不是端部 |
| 926 康泰路站 | `926-1920x1080.png` | `926-2560x1440.png` | 925、926、927；54 个设计点 |
| 929 港北路站 | `929-1920x1080.png` | `929-2560x1440.png` | 928、929、930；54 个设计点 |
| 930 塘栖站 | `930-1920x1080.png` | `930-2560x1440.png` | 仅 929、930 与一个真实存在的相邻侧；30 个设计点 |

四站均在选站后自动进入区间视图，显示上下行、当前站和相邻侧，切站会刷新标题及点位；点击点位可打开详情。1920 高度下，第二条阅读带需要图内纵向滚动。929 在组织结构真实资料中名为“港北路站”，设计版对应位置名为“兴超路站”；本轮不以名称猜测两者身份，也不修改归属。

设计页真实 V2 全线 190 点（左正线 88、右正线 89，其余为辅助线），在两种分辨率下验证全线、兴元路、康泰路、兴超路、塘栖站聚焦。截图为 `design-<站名>-<分辨率>.png`；全线恢复记录为 `design-全部-*.png`。工程轴长短链、ZDK/YDK/DK 公里标和前序距离沿用原投影与字段，未修改计算。实际物理区间仍未配置，页面展示的是明确标识的工作簿设计派生区间。

修改前的可信 AP 设计真实截图：`D:\study\NetConsole-Workspace\reports\tests\ap-design-phase5-line9-closure\final-9a9509fb\viewport-v2-1920x1080.png`。修改后见上述 `design-康泰路站-1920x1080.png`、`926-1920x1080.png`。没有同一数据状态、同一机位的组织结构修改前截图，故不制作伪造对照图。

## 回归与边界

- Renderer 定向：组织结构工作台、车站双线图、设计预览及设计页共 5 文件 42/42 通过。TypeScript 与 Renderer Production Build 通过；`git diff --check` 通过。
- Python AP 相关此前本轮 36/36 通过；Electron 测试此前本轮 345/345 通过。本轮最后一次修改只涉及 Renderer 绘图尺度与 CSS，没有 Python/Electron 主进程改动。
- 误用 `pnpm test -- <files>` 触发非目标全量 Vitest，部分无关用例因本机 `localhost:3000` 服务未启动而失败，已中止。随后精确定向回归发现 `InfrastructureWorkbench.test.ts` 三个旧默认设备视图断言失败，已按新选站行为修正，并保留手动切回设备视图的检查；42 项复验全部通过。误触发不计为全量通过。
- V1/V2 保存、版本对比、PDF 原生另存及打印没有变更；本轮只读 Electron 未重新执行写入或原生另存。旧 Phase 5 证据不能替代本轮新增行为验收。
- `PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0`。本轮没有修改真实开发库、生产库、AP UUID、里程、归属或原始工作簿。

## Git 交付

产品分支：`codex-A/ap-station-focus-integrity-20261206`，从唯一基线 `642a1437` 建立。只提交上述显示层、定向测试与本报告；未跟踪的 `docs/reports/1.5.21/` 不属于本轮。最终产品 Commit、远端 SHA 和 PR 状态以交付记录为准。
