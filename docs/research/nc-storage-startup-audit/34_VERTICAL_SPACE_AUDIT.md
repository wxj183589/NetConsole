# Phase D0.1.2｜34 垂直空间审计

## Electron 实测结果

测量对象为真实源码 Electron 的 Renderer viewport，使用 `NETCONSOLE_STORAGE_MODE=isolated_test`，数据根为一次性隔离合成数据。

| 视口 | 标题 | Tab | 查询工具栏 | 状态栏 | 第一条 Track 起始 Y | 普通图表高度 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1309×780 | 30px | 31px | 44px | 28px | **235px** | 210px |
| 1600×900 | 30px | 31px | 44px | 28px | **235px** | 210px |
| 1920×1080 | 30px | 31px | 44px | 28px | **235px** | 210px |

第一条 Track 的 Y 坐标满足任务要求的 230–270px 目标区间。Track 本体仍保留标题、统计和 210px 图表空间，没有通过压缩 Track 达成目标。

放大状态实测：

- 第一条 Track 本体：616px；
- 图表区域：520px；
- 共享时间范围和当前光标仍保留。

## 前后对比口径

D0.1.1 用户截图中第一条 Track 约从 Y=390px 开始，本轮以该截图标注作为历史基线；本轮像素值由 Electron CDP 现场测量。当前页面减少了独立 intro、两行时间筛选卡、重复模块标题和分散模式控制。

## 溢出检查

历史工作区设置 `overflow-x: hidden; overflow-y: auto`。三种视口截图未出现可见横向滚动条，Track 按页面纵向滚动。1309px 窗口的宿主底部全局状态栏仍属于 AppLayout，不在本轮页面改动范围内。

## 证据

- [layout-metrics.json](../../../../diagnostic/phase-d0.1.2/layout-metrics.json)
- [1309×780](../../../../diagnostic/phase-d0.1.2/1309x780-full.png)
- [1600×900](../../../../diagnostic/phase-d0.1.2/1600x900-full.png)
- [1920×1080](../../../../diagnostic/phase-d0.1.2/1920x1080-full.png)

