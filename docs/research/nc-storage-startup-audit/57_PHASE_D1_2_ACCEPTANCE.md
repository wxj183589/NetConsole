# Phase D1.2 Acceptance

## 状态

**PARTIAL**

公共 UI 复用与旧版业务入口拆分已完成；真实设备实时采集、真实 Syslog 连续流和真实 MESH 长列表数据未在本轮隔离 Electron 中验证。History 兼容分析域 Tab 仍保留。

## 已完成

- 公共 `V2PageHeader`、`V2QueryToolbar`、`V2StatusStrip`、`V2VirtualDataList`。
- History 使用统一 Header/QueryToolbar/StatusStrip。
- Syslog 使用统一 QueryToolbar/StatusStrip，并支持表格/有界虚拟列表。
- MESH 链路明细复用同一 VirtualDataList；MESH 使用同一 StatusStrip。
- `ContextPanel` 同时支持既有 mode 契约和 Syslog 布尔 v-model，详情内容仍由业务页面提供。
- 新增独立 Syslog 路由，保留旧 Ground Tab 兼容入口。
- 未修改采集逻辑、数据库 Schema、正式数据、Raw 或 NetConsole-Next。

## 定向测试

| 检查 | 结果 |
| --- | --- |
| `vue-tsc -b` | PASS |
| 7 个 Renderer 定向测试文件 | PASS，50 tests |
| Renderer `pnpm run build` | PASS |
| Electron 1309×780/1600×900/1920×1080 | PASS，截图和布局像素已保存 |
| Syslog 独立路由 | PASS |
| Syslog 虚拟列表切换 | PASS，宽 1520px、横向溢出 0 |
| 真实 Syslog 连续流 | NOT VERIFIED |
| 真实车载 MR 持续采集 | NOT VERIFIED |
| 真实 MESH 长列表 | NOT VERIFIED |

## Electron 布局数据

真实 Electron、隔离测试运行时、无横向溢出：

| 分辨率 | 第一 Track Y | 第一 Track 高度 | Navigator Y |
| --- | ---: | ---: | ---: |
| 1309×780 | 237px | 306px | 624px |
| 1600×900 | 237px | 306px | 744px |
| 1920×1080 | 237px | 306px | 924px |

截图：`04-history-1309x780-after.png`、`05-history-1600x900-after.png`、`06-history-1920x1080-after.png`、`07-mesh-1600x900-after.png`、`09-syslog-stream-1600x900-after-width-fix.png`、`10-syslog-independent-1600x900.png`、`11-syslog-independent-stream-1600x900.png`。

## 数据与 Git

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
HZL10_BACKUP_MODIFIED=0
NETCONSOLE_NEXT_ACCESSED=0
COMMIT=NOT CREATED
PUSH=NOT RUN
```

本轮保留已有 dirty/untracked 修改，没有执行 reset、clean、stash、commit 或 push。
