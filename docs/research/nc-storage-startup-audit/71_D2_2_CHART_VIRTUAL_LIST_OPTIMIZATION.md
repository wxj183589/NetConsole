# D2.2｜图表与虚拟列表优化

状态：`PARTIAL`

## 图表

History V2 当前采用按 metric/unit 的有限分组和流式统计。ECharts option 不再因每次 viewport 变化而完整重建；事件 markLine、选中时刻、状态阶梯和缺口语义保持在展示层。

真实 AC Link 仍通过分页数据 Adapter 进入历史轨；组件不直接承载 199 万条 Link。超过页面返回预算时必须由后端分页/降采样，不能把原始全量 Link 推给 Renderer。

## 虚拟列表

本轮没有新增另一个业务列表实现；继续复用 `V2VirtualDataList`。优化边界是：

- 后端只返回当前页和明确的总量/游标；
- 页面 key 必须包含 site/source/schema/query revision；
- Site 切换取消旧请求并清理旧展示引用；
- 详情面板只打开当前行数据，不保留跨局点的设备 ID 结果；
- 缺少字段显示空状态或 `NOT AVAILABLE`，不让整个列表失败。

## 验收状态

组件单元/类型检查 `PASS`；真实 Electron 大数据滚动 FPS、长列表内存和图表交互仍 `NOT VERIFIED`。HZL10 首查约 313 ms 的后端冷读瓶颈未被 UI 缓存掩盖，仍需正式索引或分段读取决策。

