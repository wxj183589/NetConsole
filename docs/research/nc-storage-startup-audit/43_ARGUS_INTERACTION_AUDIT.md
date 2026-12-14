## Phase D1.1 · Argus 交互基线审计

审计对象：旧版 NetConsole `RailHistoryV2View.vue` 的 Electron 实际页面。

审计时间：2026-12-12（Asia/Shanghai）。

数据模式：HZL10 `ARCHIVE / READ ONLY`；未修改备份源、SQLite、正式数据或采集逻辑。

### 本轮实际捕获

| 状态 | 截图 |
| --- | --- |
| 1600×900，顶部和两条 Track | [01-1600x900-archive.png](../../../diagnostic/phase-d1.1/audit-baseline/01-1600x900-archive.png) |
| 1309×780，顶部和部分第二条 Track | [02-1309x780-archive.png](../../../diagnostic/phase-d1.1/audit-baseline/02-1309x780-archive.png) |
| 当前指标选择器 | [03-metric-picker-current.png](../../../diagnostic/phase-d1.1/audit-baseline/03-metric-picker-current.png) |
| 事件面板与底部时间导航 | [04-bottom-events-navigator.png](../../../diagnostic/phase-d1.1/audit-baseline/04-bottom-events-navigator.png) |

### 量化基线

| 项目 | 1600×900 | 1309×780 |
| --- | ---: | ---: |
| 第一条 Track 起始 Y | 235 px | 235 px |
| 第一条 Track 总高度 | 314 px | 314 px |
| 主图表高度 | 210 px | 210 px |
| 可见数据 Track | 3（含事件轨道） | 3（含事件轨道） |
| 页面内部滚动高度 | 1456 px | 1456 px |
| 可视内容高度 | 796 px | 676 px |
| 全局 Navigator 数量 | 1 | 1 |
| Navigator 首屏可见 | 否 | 否 |
| Navigator CSS 定位 | `static` | `static` |
| 事件轨道事件点 | 430 | 430 |
| 事件表实际行 | 430 | 430 |

### 发现

1. 每条数值 Track 的 ECharts 底部仍有独立 dataZoom slider；它与页面底部共享 Navigator 重复，造成时间操作语义分裂。
2. 当前全局 Navigator 位于事件列表之后，`position: static`，滚动到页面底部后才可见，不能持续承担回放入口。
3. 事件轨道默认占用完整 Track 高度，并把 430 个事件点和文字标签同时铺开；截图显示标签在右侧重叠，事件列表也占用 249 px。
4. 指标选择器是整块展开区域，只有平面分类和搜索，没有可用性、已添加计数、来源状态或类别侧栏；在 1309×780 下会直接把第一条 Track 推低。
5. Track 标题、来源说明、完整统计、操作按钮全部常驻；用户频繁使用的折叠、放大、显示、排序、删除操作横向展开，压缩了标题和图表空间。
6. Track 之间已有共享 `selectedTime` 状态和事件点击定位入口，但页面没有独立的全局光标读数区，跨 Track 对比主要依赖各个 ECharts tooltip。
7. 当前 1309×780 没有横向溢出，但页面有效滚动距离较大；首屏只能看到第一条完整 Track 和第二条的上部。

### D1.1 改造边界

- 保留现有 Adapter、查询取消、缓存、缺口、时间语义、原始证据和回放时钟。
- 去除每条 Track 的可视 dataZoom slider，只保留一个全局时间范围与概览导航。
- 将指标选择器改为紧凑 Popover，保留搜索、分类、已添加和不可用状态。
- 将事件轨道改为轻量标记轨道，事件详情移入可折叠、限量渲染的面板。
- 将回放控制和全局时间导航设为可持续访问的底部 sticky 控件，并增加共享光标读数。
- 不在本轮引入新数据服务、数据库字段、真实数据复制或第三方图表库。

### 审计限制

本审计基于当前 Electron 页面和本轮新捕获的截图；截图本身不能证明键盘可达性、屏幕阅读器语义、Renderer 内存峰值或高频拖动下的帧率，这些项目留到实现后的定向测试和 Electron 验收。
