# AP 布点设计双线图继续收口（2026-12-06）

状态：**PARTIAL**。本轮沿用 `codex-A/ap-engineering-interval-association-20261206`，不改业务数据、数据库或打印流程。

## 本轮修改

- 草稿默认进入预览模式；需要修改时显式进入设计编辑模式。
- 预览和编辑复用 `RailApDesignConstructionPreview` 与 `RailApDesignCadDrawing`。编辑时图形使用当前草稿和工程预览投影，保存与版本管理仍由原页面处理。
- 双线轨道上下对称，AP 引出线与编号框朝向中部，曲线半径和区间标题在轨道外侧，中部保留辅助线路通道。2K 图区填满可用工作区，画布在额外高度中居中。
- 工程投影异步返回后，选中的车站重新居中。CAD 平面坐标、环境区段、归属分界和重复线路字段从主要编辑表单隐藏，底层数据模型未删除。

## 真实 Electron 只读检查

使用 `D:\NetConsoleData-dev` 的 `hzdt-09`，启动日志为 `SiteDataMode: READ_ONLY (business playback)`、`CollectionMode: DISABLED`。Electron 调试连接在独立运行时，截图和操作 JSON 保存在 `D:\study\NetConsole-Workspace\reports\tests\ap-engineering-interval-association-20261206\continued-*`。

| 视口 | 模式 | 检查结果 |
| --- | --- | --- |
| 1920×1080 | 全线预览 | 双轨、177 个正线 AP、9 个车站框；竖向可滚动 |
| 1920×1080 | 康泰路聚焦 | 双轨、54 个正线 AP、3 个车站框；当前站居中 |
| 2560×1440 | 全线预览 | 双轨、177 个正线 AP、9 个车站框；图区占满剩余工作高度 |
| 2560×1440 | 康泰路聚焦 | 双轨、54 个正线 AP、3 个车站框；当前站居中 |
| 两种视口 | 编辑 | 同一 CAD 图仍显示，编辑表单在下方；画布可滚动查看 |

本轮自动关联只读预览：正线 177 点，已有工作簿关联 158，新增可匹配候选 19，待确认/冲突/缺少工程里程/未关联均为 0。未执行批量确认或保存。上述 1920×1080 是 Electron 页面视口尺寸，未把它表述成物理显示器切换。

对照：上一轮 CAD 截图为同一证据目录下 `cad-after-*`；本轮截图为 `continued-preview-*`、`continued-edit-*` 和 `continued-association-preview-2560x1440.png`。

## 定向验证

- Renderer：`RailApDesignView.test.ts`、`RailApDesignCadDrawing.test.ts`、`RailApDesignConstructionPreview.test.ts`，24/24 通过。
- `vue-tsc --noEmit -p tsconfig.app.json` 通过；`git diff --check` 通过。
- 未运行 Renderer/Python/Electron 全量测试或 Full Gate。
- `PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0`；真实开发业务库未写入。

## 未收口

- 全局第三栏尚未统一成可拖动、可停靠、可原生脱窗的浮动面板。
- 出入线仍使用现有辅助轴，尚未复用正线式上下行双轨工程图。
- 组织结构逻辑地图与 AP 设计图仍为不同绘图组件；正式物理区间、实际 AP 归属区间、设计派生区间的映射尚未在同一图层完整呈现。
- 本轮只检查了全线和康泰路站，其他终端站、实际站点和出入线场景沿用之前证据，未对本提交重新验收。
