# D2.4｜Syslog / MESH / AP 列表性能

## 已验证

- 三局点真实 Electron API 返回了不同规模的 AC APS、当前 Link、MR 和 Ground 数据。
- D2.3 已验证 Ground、宁波12 MESH、HZL10 AC 页面可进入并显示真实业务结果；缺少模块保持无数据状态。
- 公共列表和详情组件仍只处理展示/交互，业务语义继续留在各自 Adapter/Service。

## 尚未验证

30 秒连续滚动 FPS、CPU、RSS、图表增量更新和渲染帧抖动本轮没有可靠采集，状态均为 `NOT RUN` 或 `NOT VERIFIED`。不能把 API 延迟改善等同于 Renderer 流畅度改善，也没有伪造滚动数据。

长列表的下一步应使用固定真实页面、固定视口、固定滚动脚本和同一进程采集，而不是用合成 rows 替代真实局点。
