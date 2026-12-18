# E13 · MESH 历史链路表的大范围窄页投影

**实际产品路径**：`MeshAnalysisView.reloadLinks` → `listMeshLinks` → `GET /api/rail-transit/mesh-analysis/sessions/{id}/links` → `MeshAnalysisQueryService.list_link_details`。这不是独立数据导入实验，也不改原始/最近点/监控指标/LinkCnt=0 的查询分支。

## 改动与边界

- COUNT、原范围、过滤、默认顺序及样本组的全范围 `DENSE_RANK` 保留。原来 SQLite 在整个匹配集合上排序携带几十个业务字段和关联投影，之后只交付一页。现有分页的候选是在同一条 SQLite 语句里先选择 ID、原 rank，再只给入页行补齐原列。这不是将全范围统计改成页内统计；仍用原 sort、方向、timestamp tag、record sequence、主键 ID 尾部顺序，不额外改变时间/排序。
- 仅在 `total > max(1000, 4 * page_size)` 且 `mesh_links`、`samples`、`source_files` 的 `id` 均确认为唯一整数 rowid 主键时启用。门槛是避免小输入查结构和重复查找的保守策略，不是从生产档案求出的最优点。小窗、接近全量页、旧库缺键、源键不唯一保持旧宽查询与相同 multiplicity。缺少样本行及空键仍按原 LEFT JOIN 为空。
- Rank、目标页和关联证据在同一条 SQL 的原读快照内。既有 COUNT 与页面的查询分界不变；未添加持久读事务、全量物化缓存、索引、SQLite 迁移或内存副本。只读 SQL 和返回接口中的现有诊断维持原契约；下面额外统计来自 TEST 追踪，不作运行模式字段。

## 同源 A/B 实测

父提交 `ed07be4534003c9da013dd9b7bc9dea4aed1b660`。两棵独立源码工作树从同一个 fixture 生成字节相同的 32,000 条合成链接，采用相同时间与稀疏切换关联索引；基础输入、次次请求间插入晚到记录后、及弱键兼容样本的 SHA-256 均逐项一致；纯读请求不改写明细的 SHA。固定仅用于响应诊断的测试钟和 UUID，计算状态及完整 JSON，**25 个实际 HTTP 响应摘要一致，不忽略任何 JSON 字段**。含漏样本键、NULL/零 RSSI、显式 GAP 原值、ACTIVE/STANDBY、两来源、相同时刻不同 tag、原始混合偏移文本、重复关联事件取首项、时间边界、空页、靠尾页、加记录立即可读、旧弱键仍保留重复投影。不推断真实主备物理关联；本入口是一个 MR 的 ACTIVE/STANDBY 链路明细。

| 合成请求 | 选页 SQLite VM 执行量约值：原→现 | COUNT VM 约值：原→现 | SQLite 给 Python 行：原→现 |
|---|---:|---:|---:|
| 默认页 100 行 | 7.751M → 2.221M | 0.161M → 0.161M | 100 → 100 |
| 中间 50 行页重读 | 7.809M → 2.215M | 0.161M → 0.161M | 50 → 50 |
| 近尾 17 行页 | 10.331M → 2.300M | 0.161M → 0.161M | 17 → 17 |
| 越尾空页 | 10.331M → 2.297M | 0.161M → 0.161M | 0 → 0 |
| 小窗口 7 行页 | 0.007M → 0.007M | 低于计数粒度 | 7 → 7 |
| 窗口接近全页（1,000 行） | 0.506M → 0.506M | 0.010M → 0.010M | 1000 → 1000 |
| 非唯一来源老库（宽窗口） | 14.920M → 14.920M | 0.161M → 0.161M | 4 → 4 |

SQLite progress handler 每约 1000 指令计一次；不是扫描行数、随机磁盘读取、缓存命中率、RSS 或整机可回收内存。大窗每请求最多增加 **3 条轻量 schema SELECT**，每条内部的两个 PRAGMA 也可在追踪看到（合计另 6 条 trace）；小窗两项均无。选页与 COUNT 两条主查询和最终 Python DTO 数没有减少。源表写入只有 fixture 人工追加和构造弱键用例，读查询未写原库，不宣称物理 I/O 减少。

三次热中间页壁钟中位数 **174.015→81.542 ms**，进程 CPU **174.441→81.614 ms**。机器共享、两臂少样本、首次加载受其他初始化影响；没有 P95/P99、现场或 Windows 实测外推。此项是性能候选，**不是生产源码行数减少**。

## 复现与回归

把同一 `tests/test_v2e_mesh_link_page_projection.py` 复制至独立父提交工作树。在两棵源码根分别使用项目已有 Python 依赖运行：

```sh
PYTHONPATH="$PWD/src" python -m pytest -q -s tests/test_v2e_mesh_link_page_projection.py
```

核对 `E13` 的输入签名、每场景 digest、SQLite 计数和辅助耗时。测试用隔离的 FastAPI TEST 应用和合成解析库，两臂各通过。MESH 原查询（含原始、零链路、最近点）定向回归 **131 通过，2 个旧 HTTP 测试在 Linux/x86_64 的 iperf3 初始化失败，未到达被测接口**。当前 Vue 挂载定向回归 **3 通过，61 未选**；Ruff、架构 **12/12** 通过。无现场设备、生产库、Windows 或发布。
