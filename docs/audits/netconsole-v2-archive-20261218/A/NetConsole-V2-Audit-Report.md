# NetConsole V2-A 全量代码资产审计

**结论：先审阅数据契约与回滚门禁，再批准 V2-B。** 8.6 保留为历史验证资产，不再作为独立研发线推进。产品代码未修改。

## 基线与范围

|证据域|固定点|能证明什么|
|---|---|---|
|NetConsole 产品 main|[997037d270301037cef49354e115b9f97dfe5dd4](https://github.com/wxj183589/NetConsole/commit/997037d270301037cef49354e115b9f97dfe5dd4)|完整独立克隆，Git 连通性通过，基于此检出核查代码|
|云端 8.6|b8ae8de960804b4803470a5e04c9ada31eda036c|旧分支干净；原 Git Bundle 验证，公共基底 36f6276b0166a176896a35a019e1e62432fc2b14|
|设计规范|《NetConsole V2 总体架构与详细设计规范》30 部分|含全量可视化；第 25 部分是设计指标，第 27 部分 25 条是扩展约束|
|本地 Windows、在线设备、正式库|未访问|本报告不能作为 Windows、现场、发布或迁库验收|

仓库范围限旧版 NC，不为 Next、Bridge 或 AOCI 制作迁移设计。产品 GitHub 访问为只读；未推送。当前远端没有返回之前提到的两个候选分支 ref，因此不拿旧分支截图替代这次主线。

## 首要发现

1. **先保全逐命令响应。** 主线交换机和 FIT-AP 已并行，按设备结果增量持久化；这不保证 H3C 交换机命令返回后原文立即落盘。轨旁 H3C adapter 仍在命令循环后解析，再写 UTF-8 响应文本。改造切片应向隔离模拟注入最后一条命令或解析失败，验证已保存的早先响应及重启幂等回放。
2. **区分采集完成、持久化确认和分析完成。** FIT-AP 存在分阶段回执风险；应明确成功回执以何时落盘为准。停止采集并不等待分析，但不能早于必需的持久化和封段。
3. **历史图的未知状态不能绘成确定离线。** 产品 History Archive 的 MR online 投影在 4 行受控输入中测得：online 为 1，offline、unknown、NULL 均为 0。证据不是现场发生数量；V2 需要分开 unknown、offline 和 GAP。
4. **优先测 SQL、完整性校验与查询形状。** 旧 8.6 真样基准清楚区分重建与分页，其中整库摘要占分页主要时间；主线独立 SQL 合成深页实验表明前页游标可大幅减少重复扫描，不是产品端到端提速数字。
5. **不扩大 Rust 使用。** 产品主线当前未跟踪 Rust/Cargo；8.6 有独立的 MESH PyO3 实验，Rust 热 P95 约由 4.30 ms 降到 3.82 ms，P99 没有同步收益。以 Python 为默认和对照，后续先剖析实际根因。

## 规模与覆盖

|范围|文件数|物理行（含注释和空白）|
|---|---:|---:|
|产品 Python（src 与入口）|765|359,588|
|Renderer TypeScript|216|38,380|
|Renderer Vue|181|64,253|
|Electron TypeScript|44|12,859|
|分类为测试的 Python|521|206,513|
|分类为测试的 TypeScript|329|64,870|
|独立 SQL / Rust 跟踪文件|0 / 0|0（SQL schema 由 Python 承载）|

全仓跟踪 4,272 条路径。Python AST 解析无失败；保守静态依赖扫描识别 11 个多节点循环分量，最大 20 个节点。诊断可能包含类型或延迟导入，不据此断言运行循环。≥12 行的完全一致 Python 函数体，按 AST 字面判断有 6 组，不代表有 50% 可安全删减。详见 evidence/main-static.json 与业务工作簿。

## 核验结果

|核验|结果|边界|
|---|---|---|
|架构检查（云端 TEST，已补依赖）|11/12；direct-sql-access 发现 d2_real_data_readonly_audit.py:45 的连接未归类|未放行门禁；未报正式数据库写入或安全缺陷|
|产品定向回归|122 通过、1 跳过（History V2、轨旁适配器、局点存储）|退出码 0；退出清理出现临时 Matplotlib 目录已不存在的提示，不视作 Windows 验收|
|合成 SQLite 初始化|15 个存储角色，225 角色×表，262 显式索引，52 声明外键；quick_check 通过，foreign_key_check 0|同表按角色计；不是现场库存或迁移结论|
|独立分页试验|100,000 合成 Ping，返回相同 50 行，热读取 OFFSET P95 8.796 ms，已知前页游标 0.096 ms|不含游标获取，不是产品 UI 或冷盘|
|8.6 已完成的真样|Quick Ping/Syslog 93,132 条隔离重建；Heartbeat 34 段、74,347 条历史结构化记录做了字节级传输验证|Heartbeat SQLite/真实 UI 未获验收；不代表主线也拥有这些能力|

## 建议批准的顺序

1. 审阅本报告和模块映射，先定局点域、原始段、观测身份、校验、原子提交/恢复和旧格式兼容。
2. 如批准 V2-B，先在独立目录实现数据契约和影子存储验证，再以受控采集切片验证先落盘后解析。正式库不动。
3. 原始证据和重放契约稳定后，再接回 History V2 与分析界面。没有时间/身份依据就保留未知。最终由用户本地 Windows 逐项验收。

## 交付索引

- [当前架构与调用链](NetConsole-V2-Architecture-Current-State.md)
- [模块迁移工作簿](NetConsole-V2-Module-Mapping.xlsx)
- [数据库审计](NetConsole-V2-Database-Audit.md)
- [性能基准](NetConsole-V2-Performance-Baseline.md)
- [Rust 八方向评估](NetConsole-V2-Rust-Evaluation.md)
- [实施与迁移路线](NetConsole-V2-Implementation-Roadmap.md)
- [风险清单](NetConsole-V2-Risk-Register.md)
- [DevStatus](NetConsole-V2-DevStatus.md)
