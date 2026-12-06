# AP 布点设计存车线范围与方向标识定向验收

日期：2026-12-07。分支：`codex-A/ap-engineering-interval-association-20261206`。PR #135 保持 Draft。

## 修改范围

存车线原先将源表首末 AP 的投影坐标左右各延伸 400px，造成星河北路站中心左侧出现没有工程依据的辅助轨道。现按所属方向的车站锚点和该条存车线有效 AP 的工程投影坐标计算绘制范围：全部在中心右侧时从中心画到最右 AP，全部在左侧时从最左 AP 画到中心，跨中心时按 AP 分布画。源表 AP 覆盖范围仍单独标示；没有有效 AP 或有效车站中心时不画推定轨道。AP 点位、编号框和 ZDK/YDK 公里标继续使用原工程坐标。

两条存车线与正线之间的纵向距离由约 320/180/320px 收到 210/120/210px。引线和编号框向轨道收近，密集点位的标签按内外两侧分槽；车站框及下方公里标仍可读。方向文字从双线中部移到轨道公里标外侧，上行与下行分别使用当前可视区水平中心；聚焦、平移、缩放与编辑模式共用该规则。文字避开居中的车站框，上行文字占用画布下缘额外 35px，不改变轨道或 AP 的工程坐标。

## 定向验证

- Renderer 绘图与施工预览组件：2 文件，20 项通过。覆盖中心左右、跨中心、逆序输入、无有效 AP、缺失或无效中心、ZDK/YDK 独立里程、标签间距、全线与聚焦投影、方向文字随视口滚动。
- `vue-tsc -b` 与 Renderer Production Build 通过；`git diff --check` 通过。未执行 Renderer、Python 或 Electron 全量测试。
- 真实开发数据 `D:\NetConsoleData-dev` 在 Electron 只读业务模式下验收。星河北路站中心 ZDK51+370，左线 ZDK51+545 / +695、右线 YDK51+545 / +695；两条存车线轨道起点分别贴合各自方向的站中心投影，终点为最远有效 AP，中心左侧无延伸线。SVG 审计确认轨道 y=380/500，正线 y=170/710，4 个 AP 均有引线和绿色框，框未重叠；方向文字始终等于滚动视口的水平中心。1920×1080 与 2560×1440 的全线、站点聚焦、2560 编辑模式以及平移/放大/重置均完成截图检查。
- Workspace Layout 单独检查因 1 处既有未受管工作树目录、5 处既有非规范 temp 容器返回 FAIL；本轮未修改或清理这些路径。该结果不计作本轮定向验收通过。

## 截图与日志

证据目录：`D:\study\NetConsole-Workspace\reports\tests\ap-design-preview-two-20261206\`。

- 旧轨道参考：`before-user-reference.png`、`before-direction-electron-2560x1440.png`、`before-direction-user-2560x1440.png`。
- 新图全线：`direction-full-1920x1080.png`、`direction-full-lower-1920x1080.png`、`direction-full-2560x1440.png`。
- 新图聚焦：`direction-focus-1920x1080.png`、`direction-focus-lower-1920x1080.png`、`direction-focus-2560x1440.png`。
- 编辑、平移与缩放：`direction-edit-2560x1440.png`、`direction-edit-lower-2560x1440.png`、`direction-pan-2560x1440.png`、`direction-zoom-2560x1440.png`。
- 操作与坐标：`electron-compact-audit.cjs`、`electron-direction-audit.json`；运行日志 `compact-dev.stdout.log`、`compact-dev.stderr.log`。

状态：本轮定向功能验收 PASS。正式存车线工程端点仍未提供，绘图未推定该数据。`PRODUCTION_DATA_MODIFIED=0`，`DATABASES_REMOVED=0`。
