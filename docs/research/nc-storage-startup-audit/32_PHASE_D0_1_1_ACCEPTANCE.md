# Phase D0.1.1｜32 最终验收

最终状态：`PARTIAL`

## 已完成

1. 普通 Ping/Heartbeat RTT 合并为规范 `ping_rtt`，旧别名只做兼容解析；
2. Quick Ping / kuaiping 使用独立 `metric_id`、`source_id`、`data_adapter`、时间语义和事件来源；
3. 指标注册表补齐来源、单位、类型、聚合和 Authority 字段；
4. Track 默认高度提升，支持折叠、放大/还原和拖动调整高度；
5. RTT、百分比、dBm、状态轨道使用更合理的坐标轴；
6. 长历史按指标分桶保留 First/Min/Max/Last，并在共享 viewport 变窄时请求更高精度；
7. D0/D0.1 的四个 V2 模块、共享时间轴、取消、缓存、缺口、事件和 synthetic/read-only 标记保留。

## 定向验证

```text
pnpm exec vitest run src/components/charts/historyV2Chart.test.ts src/components/charts/HistoryV2Track.test.ts src/adapters/historyV2.test.ts src/adapters/historyV2Parity.test.ts src/navigation/registry.test.ts
PASS：5 files / 25 tests

pnpm exec vue-tsc -b
PASS

.\\.venv\\Scripts\\python.exe -m pytest -q tests/test_ground_unattended_quick_ping.py tests/test_ground_unattended_quick_ping_repository.py
PASS：37 passed
```

## 未完成

- 未启动真实 Electron，未生成 1920×1080、1600×900 和放大/拖动/折叠截图；
- 未接入真实旧版 Ping、Heartbeat 或 Quick Ping 历史查询；
- 5/10/15 Track、24 小时/7 天/30 天的真实 Renderer 内存和实例数量尚未做 Electron 实测；
- Live 仍是合成展示控制，不代表真实采集线程验收。

## 数据与 Git 安全

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
REAL_DATA_ACCESSED=false
SCHEMA_CHANGED=0
RAW_MODIFIED=0
COMMIT=NOT CREATED（按任务明确要求）
PUSH=NOT RUN（按任务明确要求）
```

本轮只修改旧版 V2 Renderer、合成 Adapter、定向测试和 29–32 报告；未访问 NetConsole-Next，未执行 reset、clean、stash、迁移或正式数据操作。

