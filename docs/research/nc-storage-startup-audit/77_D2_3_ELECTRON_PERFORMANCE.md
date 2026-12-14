# D2.3｜真实 Electron 性能与交互证据

更新时间：2026-12-12

状态：`PARTIAL`

## 1. 测量边界

- 运行对象：NetConsole 旧版真实 Electron，Vite Renderer，真实三局点数据根。
- 入口：Electron CDP；页面通过真实全局导航菜单点击进入。
- 分辨率：`page.setViewportSize()` 得到的 Renderer 内容视口为 1309×780、1600×900、1920×1080；Electron 窗口本身实际启动为主显示器最大化，首次观测内容区为 2560×1392。因此这些是固定内容视口证据，不冒充物理显示器截图或 FPS 基准。
- 页面指标：DOM 节点数、JS heap、滚动宽高、Resource Timing、Backend `API_PERFORMANCE_PROFILE`。

## 2. 启动矩阵

| 局点 | Backend health ready | Renderer mounted | desktop interactive | 结果 |
| --- | ---: | ---: | ---: | --- |
| `hzdt-09` | 约 3.229 s | 约 3.639 s | 约 3.996 s | `PASS` |
| `宁波地铁12号线` | 约 3.229 s | 约 3.639 s | 约 4.034 s | `PASS` |
| `hzl10` | 约 3.213 s | 约 3.607 s | 约 4.012 s | `PASS` |

此前普通启动会进入生产初始化并在真实大库上出现约 31.8 s 的启动瓶颈；本轮只读快照路径跳过该写入型初始化后，三个代表局点均稳定在约 4 s interactive。这个改善属于启动安全/路径优化，不代表正式可写生产启动已完成同等迁移。

## 3. Renderer 视口与内存采样

### 3.1 小局点 `hzdt-09` 运维工作台

| 内容视口 | DOM 节点 | JS heap | 横向/纵向滚动 | 结果 |
| --- | ---: | ---: | --- | --- |
| 1309×780 | 951 | 约 43–44 MB | 无溢出 | `PASS` |
| 1600×900 | 951 | 约 43–44 MB | 无溢出 | `PASS` |
| 1920×1080 | 951 | 约 43–44 MB | 无溢出 | `PASS` |

### 3.2 大局点 `hzl10` AC 管理页

| 内容视口 | DOM 节点 | JS heap | 横向/纵向滚动 | 结果 |
| --- | ---: | ---: | --- | --- |
| 1309×780 | 5,957 | 约 119 MB | 1309×780 | `PASS`（无布局溢出） |
| 1600×900 | 5,957 | 约 114 MB | 1600×900 | `PASS`（无布局溢出） |
| 1920×1080 | 5,957 | 约 120 MB | 1920×1080 | `PASS`（无布局溢出） |

该结果证明页面在三个内容视口可渲染；它不等同于长时间滚动流畅度。HZL10 的 AP 列表仍是本轮最值得继续优化的 Renderer/Repository 组合路径。

## 4. 真实页面和 API 采样

| 局点/页面 | 现场结果 | 采样 |
| --- | --- | --- |
| `hzdt-09` Ground | 真实归档回放可见，页面明确只读 | 页面正常，无横向溢出 |
| `hzdt-09` Syslog | 当前局点无可用运行索引 | `暂无数据`，按缺失数据处理 |
| `hzdt-09` MESH | 无 AC Raw 页面来源 | 0 来源，不伪造记录 |
| 宁波12 Ground | 2026-09-01 已完成运行，真实归档可见 | 页面正常 |
| 宁波12 MESH | 8 个来源、4 列车/7 MR、732,713 条链路记录 | 页面加载约 0.2 s；DOM 约 1,652；heap 约 74 MB |
| HZL10 AC | 948 AP、933 在线、15 离线 | `/ac-management/summary` 约 341 ms；`/ac-management/aps` 约 560 ms |
| HZL10 Ground | 2026-11-25 运行索引，登记 Ping 样本 11,270,819 | 页面正常；Heartbeat API 约 1,283 ms |
| HZL10 Syslog | 文件资产存在，但当前运行索引没有加载出表格记录 | `暂无数据`，不把文件存在等同为页面已回放 |
| HZL10 旧 MESH 页面 | 0 个持久化分析来源 | 加载约 1.6 s；未触发写入型本地扫描 |

## 5. 进程 RSS 采样

在 `hzdt-09` 运行稳定阶段采集到的近似 RSS：Electron 主进程约 108 MB，Renderer 约 153 MB，Backend Python 约 245–248 MB，Vite Node 约 178 MB。该采样用于识别数量级，不是 30 分钟稳态或 FPS 认证结果。

## 6. 性能矩阵结论

| 维度 | 小：hzdt-09 | 中：宁波12 | 大：hzl10 |
| --- | --- | --- | --- |
| 首屏/interactive | 约 3.996 s，`PASS` | 约 4.034 s，`PASS` | 约 4.012 s，`PASS` |
| 查询 P50/P95 | SQLite Link 冷读约 2.3/1.3 ms（不同查询口径） | 约 34.5/28.5 ms | 约 313.5/290.1 ms |
| 分页 | Reader 定向回归通过 | 真实页面未执行分页操作 | 真实页面未执行分页操作 |
| 滚动/FPS | `NOT RUN` | `NOT RUN` | `NOT RUN` |
| 图表更新 | `NOT RUN` | `NOT RUN` | `NOT RUN` |
| RSS | 采样，非认证 | `NOT RUN` | Renderer heap 约 114–120 MB，进程 RSS `NOT RUN` |
| Site 切换 | API 作用域回归通过；同进程长时切换 `NOT RUN` | 同左 | 同左 |

当前最大共同瓶颈仍是 HZL10 Online-MR Link 的无业务索引全表扫描；不建议在没有候选迁移和端到端证据前引入 Rust/Arrow。

