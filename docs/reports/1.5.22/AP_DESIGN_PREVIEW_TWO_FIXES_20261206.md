# AP 布点设计预览两项收口（2026-12-06）

状态：**PASS**，限本轮两项展示修改与定向验收。分支 `codex-A/ap-engineering-interval-association-20261206`。未处理打印、组织结构或第三栏。

## AP 点位颜色

CAD 图原来把 `uncertain` 或待确认区间来源直接映射为灰色。这是关联资料状态，不能让正常 AP 点位视觉退灰。预览 CAD 图的正线及辅助线 AP 默认使用现有绿色 `#34d399`；禁用或间距超限的红色语义保留。独立工程轴的预览 AP 使用绿色，选中态使用深绿色，编辑模式复用该图。

## 存车线靠站绘制

正式接轨点缺失时，原实现只把源表存车线放在独立长轴。现在按源表记录的方向、所属车站、AP ID 和实际公里标，通过对应正线的 `ChainageAxis.coordinate()` 投影。左、右存车线分轨放在上下正线之间的中部通道；线段仅覆盖首末源表 AP 的已观测范围，不要求存车线端点，也不绘制无资料的道岔连接线。完整接轨资料的既有连接绘制保持原路径。选站与“存车线”筛选都能看到投影点位。

真实杭州地铁 9 号线二期 V2 草稿只读核对：星河北路站左、右存车线各有 2 个 AP，源表里程均为 51+545 至 51+695；连续工程坐标分别为 4853.296–5003.296 m 和 4863.032–5013.032 m。两条线在全线与本站聚焦图中均显示；未把源表 AP 范围声明为正式工程端点。

## 定向验收

- Renderer 绘图和预览组件：2 个文件，13 项通过。
- Python 工程投影：11 项通过；Ruff、TypeScript、Renderer Production Build、`git diff --check` 通过。
- 真实 Electron 使用 `D:\NetConsoleData-dev` 的只读业务模式。1920×1080 和 2560×1440 下，全线图有正线 AP 177 个、存车线 AP 4 个、左/右存车线各一条；全线 AP 标记颜色集合仅 `#34d399`，灰色标记 0 个。星河北路站聚焦显示康泰路站、星河北路站、兴盛路站及 4 个存车线 AP。“存车线”筛选保留两条线和 4 个 AP。出入线 9 个真实 AP 的独立预览轴文字均为绿色。
- 截图和操作 JSON：`D:\study\NetConsole-Workspace\reports\tests\ap-design-preview-two-20261206\`，包括 `full-*`、`full-storage-*`、`station-storage-*`、`access-2560x1440.png` 和 `electron-audit.json`。
- Workspace Layout 检查仍因既有 1 处未受管工作树目录与 5 处非规范 temp 容器失败；本轮未移动或删除这些非本任务目录。未执行全量测试。

`PRODUCTION_DATA_MODIFIED=0`；`DATABASES_REMOVED=0`；真实开发业务库未写入。原有未跟踪 `docs/reports/1.5.21/` 保留。
