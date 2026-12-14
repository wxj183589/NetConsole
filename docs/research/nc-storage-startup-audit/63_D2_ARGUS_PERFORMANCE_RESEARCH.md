# 63｜D2 Argus 性能机制研究

状态：`PASS（资料研究）/ NOT VERIFIED（NC 对标实测）`

研究对象：[Ray-lea/Argus](https://github.com/Ray-lea/Argus) 及其公开 Release 说明。Argus 是 Rust + GPUI Kit 的 Windows 原生任务管理器；其架构不能直接替换 NC 的 Electron/Vue，但公开性能说明可作为交互机制参考。

## 可迁移的机制

1. 采样与界面读取解耦：后台准备采样结果，UI 读取已完成批次，避免每次绘制触发慢采集。
2. 空闲时减少重绘：页面、窗口或轨道不活动时不持续刷新；实时页和历史页共享数据模型但不共享无界刷新。
3. 列表和图表都以增量/有界数据为中心：避免每次滚动或光标移动重新构造全量模型。
4. 慢查询不阻塞启动：低优先级数据延后准备，先显示窗口和轻量摘要。
5. 历史轨道使用统一时间语义和稳定光标；日期/时区信息不能在跨日时丢失。
6. 窄窗口将低频操作收进更多菜单，而不是把主要内容压缩到不可读。

公开 Release 的可核对证据包括：v0.7 说明“减少界面静止时的重绘”；v0.6 说明采样与数据刷新并行、列表滚动与历史图表单帧成本下降，以及慢计数器改为后台读取；v0.8 说明采集层与界面重构后单次采样约减半、隐藏到托盘后的专用显存约减半。见 [Argus releases](https://github.com/Ray-lea/Argus/releases)。

## NC 的落地顺序

### P0：先修正数据访问

- 建立只读 Archive Reader，按时间/Snapshot 分段；
- 给候选库补齐与实际查询形状匹配的索引；
- Parser 结果进入有界、可取消缓存；
- Raw evidence 按需读取，不把全量 Raw 转成 Renderer 对象。

### P1：再修正 Renderer

- 采样、聚合、ECharts option 和绘制生命周期分离；
- SharedTimeCursor 只广播时间位置和已缓存的批次，不触发每个 Track 全量查询；
- 隐藏模块/折叠轨道停止无意义重绘；
- V2VirtualDataList 批量追加且保持滚动位置；
- 真实 Electron 采集首屏、FPS、CPU、RSS 和取消响应。

### P2：最后评估 Rust/列式格式

只有 P0/P1 后仍存在真实 CPU 或内存瓶颈，才做 Rust/Arrow/Parquet/DuckDB 对照。

## 不应照搬

不建议为了模仿 Argus 直接改 Tauri/GPUI、重写全局 UI 或把所有业务状态放到一个 Store。NC 的业务模块和历史数据 Authority 必须保持独立，公共组件只负责展示和交互。
