## Phase D1.1 · 全局时间导航

### 所有权

历史图表只保留 ECharts `inside` zoom；可视时间范围、Overview、事件标记、回放控制由页面底部唯一的 `HistoryV2TimeNavigator` 管理。这样 Track 内部不再出现第二条独立缩略导航。

### 操作

- Slider 两端：改变所有 Track 的共享 `viewport`。
- Overview 中间拖动：保持区间宽度整体平移。
- Overview 滚轮：以光标附近为中心缩放时间范围。
- Overview 双击：恢复完整历史范围。
- 事件 marker：设置共享 `selectedTime`。
- 图表 axis pointer：同步共享光标和各 Track 读数。
- ARCHIVE：显示播放/暂停、回到起点、0.5x/1x/2x/5x。
- SYNTHETIC：保留历史/Live、回到最新、暂停/继续。

### 可读性和安全边界

Navigator 使用 sticky 底部样式，保留背景和阴影避免与图表混淆；其事件 marker 最多渲染 300 个，完整事件仍由事件面板过滤查看。查询仍由现有 Adapter、AbortController、有界缓存和当前 `viewport` 触发，未增加全量加载路径。

### 验证

Electron 实测：1309×780、1600×900、1920×1080 均为 1 个可见 Navigator、1 个可见 Element Slider、无页面级横向滚动；回放和事件点击都可移动共享光标。
