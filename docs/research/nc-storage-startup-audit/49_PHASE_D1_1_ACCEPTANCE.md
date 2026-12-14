## Phase D1.1 · 最终验收

### 范围

旧版 NetConsole 历史数据 V2 工作台；保留 D1.0 HZL10 ARCHIVE / READ ONLY 能力，只修改前端 UI、图表显示和交互状态。

### 验收结果

| 项目 | 状态 | 证据 |
| --- | --- | --- |
| 单一全局时间导航，移除 Track 重复 slider | PASS | `historyV2Chart.test.ts`；Electron 1 个可见 Slider/Navigator |
| 指标搜索、分类、已添加和源可用性 | PASS | 指标 Popover 截图；Quick Ping 显示源无数据 |
| Ping RTT / Heartbeat 规范指标不重复 | PASS | 既有注册表/Adapter 测试集 20 项通过 |
| Quick Ping 不错误并入普通 Ping | PASS | 既有 metric registry 与 archive adapter 测试 |
| Track 折叠、放大、拖高、排序、隐藏、删除 | PASS | Track 组件测试和 Electron 放大/拖动路径 |
| 共享时间光标和跨 Track 读数 | PASS | Electron pointer 和事件定位实测 |
| 事件 marker + 折叠筛选面板 + Raw ref | PASS | 事件定位截图；最多渲染 200 行 |
| 长历史峰值和缺口语义 | PASS | 既有 First/Min/Max/Last 测试及 7 天真实截图 |
| 1309×780 / 1600×900 / 1920×1080 Electron 布局 | PASS | 12、13、14 号截图和像素表 |
| Renderer 定向测试 | PASS | 6 files / 20 tests passed |
| Renderer typecheck | PASS | `pnpm exec vue-tsc -b` |
| Renderer production build | PASS | `pnpm run build`；仅有既有 CSS/chunk warning |

### 阶段结论

**PASS（D1.1 UI/交互范围）**：历史工作区已从多张独立图表卡片收口为共享时间轴、共享光标、紧凑指标管理、轻量事件轨道和固定底部回放控制的工作台。

**PARTIAL（真实数据范围）**：HZL10 备份未包含 Quick Ping 原始数据；其他三个 V2 模块本轮没有接入真实数据。这是数据覆盖边界，不是用合成数据冒充真实验证。

### 数据和仓库安全

`PRODUCTION_DATA_MODIFIED=0`；HZL10 备份源、SQLite、Raw、旧采集逻辑和 Schema 未修改。未执行 Commit、Push、Reset、Clean 或 Stash；保留工作树既有 dirty/untracked 修改。
