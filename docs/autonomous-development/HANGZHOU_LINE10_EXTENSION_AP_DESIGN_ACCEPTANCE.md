# 杭州 10 号线二期、三期及杭德线 AP 布点验收

2026-12-09，**PARTIAL**。杭州 10 号线正式局点 `hzl10` 已保存三个 V1-r2 工程草稿。正式发布版本数为 0。原始工程表与组织节点的命名和数量差异逐项列在[来源及待核验清单](TASK03_HANGDE_SOURCE_PREFLIGHT.md)。

| 工程 | 来源记录 | Electron 工程统计数量 | 融二备二 ODF | 融二备一 ODF | 草稿 Excel |
| --- | ---: | ---: | ---: | ---: | --- |
| 二期 | 90 | 90 | 360 | 270 | 杭州10号线二期-草稿-V1-r2.xlsx |
| 三期 | 84 | 84 | 296 | 222 | 杭州10号线三期-草稿-V1-r2.xlsx |
| 杭德 | 464 | 499 | 2220 | 1695 | 杭德线-草稿-V1-r2.xlsx |

来源记录按稳定点位 ID 计数。工程统计按有效行的工程数量累计，段内成组编号、已取消道岔及试车线汇总引用影响两者的差值。杭德 499 与原表汇总 498 的差异保留供工程复核。折返及存车线十条已纳入三期草稿。

原件含 12 个工作表、418 个红字单元格、627 个带缓存的公式、7 个嵌入媒体。逐表位置及媒体摘要见 Workspace `reports/maintenance/task03-workbook-source-manifest.json`。三份 V1-r2 Excel 回读核验了点位 ID 和各自 2、2、11 行光纤明细。在 Workspace 的 `test-data/NetConsole/_evidence/task03-engineering/` 下按表中文件名打开。文件 SHA-256 见同目录 `draft-export-fiber-manifest.json`，单库回滚及原项目清单见 `formal-drafts-receipt.json`。

真实源码 Electron 在隔离局点以 1920×1080、2560×1440 浏览三个项目，六张截图由 `reports/maintenance/task03-design-electron.json` 索引。产品模块 20 项 Renderer 定向回归通过。正式发布、正式方案导出及安装升级仍待相应门禁。

正式库只在杭州 10 号线设计库写入本轮草稿。现场采集状态为 DEFERRED_NO_FIELD_ENVIRONMENT。

## Electron 写入闭环及工程资料门禁

杭德线点位搜索和详情在真实源码 Electron 通过。源码 Electron 编辑请求被隔离测试只读门禁以 HTTP 403 `ISOLATED_TEST_READONLY` 拒绝。另在带 `copy_validation` 来源标记的独立测试副本通过 API 修改 `Z01-AP01` 备注，HTTP 200；重建 FastAPI 应用后再次读取 HTTP 200，修订从 2 增至 3，确认写入持久化。结构化收据为 Workspace `reports/maintenance/task03-edit-electron.json`，光纤双分辨率复核为 `task03-fiber-electron.json`。这项 API 验证不能替代 Electron 编辑保存及 GUI 重启验收，后者仍为 NOT VERIFIED。

三工程仍是 V1-r2 草稿，发布版本数为 0。项目端点、线形/长短链归属、二期站名异文、杭德站名与数量差异以及三期十条折返/存车线来源需按 `TASK03_HANGDE_SOURCE_PREFLIGHT.md` 逐项确认。不能以草稿通过浏览或导出验收替代正式工程复核。

TASK-03 最终状态维持 PARTIAL。现场资料缺失项可以并行整理，正式发布不得标记 PASS。
