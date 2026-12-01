# RC-1 发布评估

**PARTIAL，暂不建议正式发布。** 基线 `15cd9679`。发布制品依据仍为 UI-8 的 Windows x64 解包 smoke。安装态、八小时综合稳定性和原生业务剩余门槛尚未关闭。[逐项验收](RC1_ACCEPTANCE_MATRIX.md) · [契约和限制](RC1_ISSUES.md)

## 本轮证据

- 定向回归 102 项通过，AP 组新增独立用例通过，改动文件 Ruff 通过。AP 组证据取自仓库中的 H3C 真实采集存档，用试验数据库重放持久化与 API。
- 百万行结构化单源 SQLite，主图冷查询 3.170 秒，构建 0.014 秒，JSON 编码 0.089 秒，Payload 995,534 B。暖查询 P50 3.169 秒，Python tracemalloc 峰值 22.97 MiB。轨旁图冷查询 21.543 秒，暖查询 P50 17.482 秒，Payload 6,045,024 B 与峰值 143.94 MiB。每种图只有四次采样，未报告 P95/P99。
- 历史主图百万记录为 2.322 秒、约 0.949 MiB。当前主图 Payload 规模相近，单次冷查询更慢。轨旁历史样本上限和查询模式需对齐后才能判断变化。以上测试不包括原始日志解析、Electron 图表首屏或交互。
- 解包制品和地面合成组件八小时运行均在 16:01 启动，结果待采集。前者运行汇总计数，后者使用本地合成输入。二者的设计范围不包含八小时综合 Electron 工作负载。

证据目录为 Workspace 的 `reports/tests/rc-1`。运行日志仅保留在各自的隔离根中。既有 UI-8 演示目录保持原状。

```text
PRODUCTION_DATA_MODIFIED=0
ORIGINAL_DEV_DATA_MODIFIED=0
DATABASES_REMOVED=0
```
