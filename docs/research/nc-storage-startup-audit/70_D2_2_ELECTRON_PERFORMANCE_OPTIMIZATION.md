# D2.2｜Electron / Vue 性能优化

状态：`NOT VERIFIED`（代码定向检查 `PASS`）

## 已实施的低风险修改

- History V2 图表初始化继续使用 Canvas 和公共 `createTimeChartInitOptions`，不关闭 dirty rect 默认能力。
- 结果变化只在 points/events/domain/query/track/title/selectedTime 等关键引用变化时重新生成 option。
- viewport 拖动只 dispatch ECharts `dataZoom`，不触发完整 series 重建。
- 图表 summary、metric/unit grouping、axis bounds 均改为单次遍历，降低 10 万级点数组的临时对象和重复扫描。
- Adapter 继续负责业务语义、来源身份、缺失字段和时间语义；公共组件不读取局点目录或业务数据库。

## 已验证

- Renderer 相关 4 个文件、13 个测试通过。
- `vue-tsc --noEmit` 通过。
- 组件在不同 metric/unit 分组、状态轨、缺口和事件标记测试中保持既有输出契约。

## 未验证

由于本轮不将新历史数据根注册为默认可写 Electron Authority，未宣称以下项目通过：真实 Electron 首屏、1920x1080/2560x1440/3840x2160、滚动 FPS、ECharts 更新耗时、Renderer/Backend CPU、RSS、取消响应和跨站点切换。

这些项目必须在明确只读/隔离 Authority、启动写入门禁和可回滚边界后执行，不能用 Vitest 或 `vue-tsc` 代替。

