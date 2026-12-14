# Phase D0.1｜27 V2 视觉验收

状态：`PARTIAL`

## 验收矩阵

| 条件 | 状态 | 证据 |
| --- | --- | --- |
| 四个模块使用独立 Track 工作区 | `PASS`（合成原型） | `RailHistoryV2View.vue` 四个 Tab；每个 Tab 按模块指标生成 Track |
| 连续/状态/事件正确区分 | `PASS` | `HistoryV2Track.vue`、state step line、event timeline |
| 不同单位默认不共用 Y 轴 | `PASS` | 单 Track 只使用自身单位；图表基础仍支持多轴 |
| 添加/搜索/分类/计数 | `PASS` | Track picker 按当前模块分类 |
| 删除/隐藏/显示/排序 | `PASS` | Track header 操作按钮与状态保留 |
| 时间范围与 Overview Navigator | `PASS`（代码路径） | `HistoryV2TimeNavigator.vue`、共享 viewport |
| 光标和事件联动 | `PASS`（代码路径） | `pointer-change`、事件行和共享 selectedTime |
| 缺口不插值、不补零 | `PASS` | 既有 null gap 与新增 Track 统计测试 |
| 1920×1080 | `NOT VERIFIED` | 未启动真实 Electron 截图验收 |
| 1600×900 | `NOT VERIFIED` | 未启动真实 Electron 截图验收 |
| 四个 Electron 截图、Track 面板、多 Track 联动截图 | `NOT RUN` | 当前任务禁止真实数据接入，未伪造截图 |

## 定向验证

```text
pnpm exec vitest run src/components/charts/historyV2Chart.test.ts src/adapters/historyV2.test.ts src/adapters/historyV2Parity.test.ts src/navigation/registry.test.ts
PASS：4 files / 20 tests

pnpm exec vue-tsc -b
PASS

pnpm run build
PASS：Vite production build；保留仓库既有 ::highlight 和大 chunk warning
```

本轮没有修改旧业务页面、采集逻辑、数据库、Raw 或正式数据。真实 Electron 验收需在可控的合成后端/隔离安装态补做，不能用浏览器开发环境截图代替。
