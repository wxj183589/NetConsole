# NetConsole Visual Design Evolution

## Pulsar 0.9.0 对标

研究固定于 `e353886a77c51d52c6c0b15843a385c046a719e9`。发布元数据给出的便携包 SHA-256 为 `4c3d03deca9227063e5c849dae63b62ccede105ba20b12a0f9ef5f79b0c076d0`。本机未找到用户附件，从同一官方 Release 获取了完整便携包，实包 SHA-256 一致。ZIP 共六项，主程序、设置、详情和传感器 EXE 的文件及产品版本均为 0.9.0，Authenticode 返回 NotSigned。Windows Sandbox 入口缺失且 VMware 授权服务未运行，未进行隔离启动。包核验见 [二进制证据](../../../../reports/tests/ui-design-evolution/pulsar-binary-evidence.json)。研究使用官方源码和界面截图。NetConsole 实现为原创 Vue/CSS，仅采用设计思想。[发布记录](https://github.com/oMaN-Rod/Pulsar/releases/tag/v0.9.0) · [固定版本截图](https://github.com/oMaN-Rod/Pulsar/tree/e353886a77c51d52c6c0b15843a385c046a719e9/docs/images)

| 界面 | 参考证据 | 采用的设计思想 |
| --- | --- | --- |
| 主显示与 Floating Overlay | `overlay-floating-pill.png`、`crates/pulsar-monitor/src/overlay.rs` | 数字和单位相邻，胶囊用于一眼可辨的状态 |
| Settings 与 Theme | `settings-theme.png`、`crates/pulsar-monitor/ui/settings.slint` | 主题预览、分组与明确的当前选项 |
| System Details | `details-0.png`、`crates/pulsar-monitor/src/details/` | 高密明细保持稳定底色，分组再按需展开 |
| Desktop Widget | `widget-acrylic.png`、`crates/pulsar-monitor/src/widget.rs` | 材质和布局分别可选，图形依据指标选择 |
| Hover Popup | `popup-cpu-simple.png`、`popup-cpu-standard.png`、`popup-cpu-detailed.png`、`crates/pulsar-monitor/src/popup/` | 一眼读值、趋势摘要、完整详情分层 |
| Context Menu 与 Profiles | `menu-popups.png`、`menu-profiles.png`、`crates/pulsar-core/src/profile.rs` | 常用动作就地提供，配置可恢复，桌面行为需独立验证 |

## Visual Design Tokens

| 角色 | NetConsole 现有令牌与约束 |
| --- | --- |
| Background / Surface / Surface Elevated | `--nc-bg-app`、`--nc-bg-panel`、`--nc-bg-elevated`；表格与日志使用不透明工作面 |
| Glass Surface | 试点 `--device-glass-surface`，90% elevated surface，12 px backdrop blur，支持缺失、减少透明度和强制颜色时使用实色 |
| Border / Text Primary / Text Secondary | `--nc-border`、`--nc-text-primary`、`--nc-text-secondary`；正文及告警需通过双主题对比度审查 |
| Accent / Success / Warning / Danger / Info | `--nc-primary` 与现有状态令牌；胶囊始终保留文字，颜色和圆点辅助扫描 |
| Focus / Hover | `--nc-text-active` 焦点描边，`--nc-bg-hover` 悬停背景；键盘有等价入口 |
| Density | 设备行 40/50 px，列偏好和交互命中区保持原契约 |

深色作为设计评审的首选示例，Light 和 Auto 沿用现有主题解析。保留已有安装和用户主题设置。半透明和密度是设备页会话选项。默认由现有布局决定，当前试点使用实色和紧凑模式。跨会话偏好保存需要项目统一的 UI Settings 层设计。

## 指标表达

| 组件 | 使用条件 |
| --- | --- |
| Mini Sparkline / Trend Arrow | 设备、FIT-AP 最近同口径序列；只用有采样时间、方向可靠的数值 |
| Area Graph / Line Graph | 统一时间窗的负载或连续 RSSI；注明单位及空缺，MESH 沿用精度和数据来源 |
| Ring Gauge / Level Meter | 单一有界占比；AC CPU/内存优先短 Level Meter，只显示合法 0–100 |
| Segment Meter / Bullet Meter | 已知总数的分类占比 / 含目标或阈值的光衰；阈值缺失时显示读数 |
| Heat Strip / Range Rail | 有序时间格的事件强度 / 含上下界的区间与当前点 |
| Status Pill / Status Bubble | 关键状态文字 / 辅助聚合提示；Bubble 具备辅助文本和键盘访问 |

空缺显示「—」或原因，零值明确显示 0。趋势图需要同对象、同单位、同时间轴的历史契约。复用现有 ECharts 主题和数据源。设备在线占比复用现有连接测试快照及局点范围，刷新走现有按钮，实时状态与历史采样频率由各数据源决定。

## 三级详情

Simple 用状态胶囊和短提示，Standard 用现有 ContextPanel，Detailed 进入档案、历史或原始数据工作区。Hover 和 Focus 只给简短提示，点击或 Enter 打开持久详情。关闭时回到触发器。

| 业务对象 | Simple → Standard → Detailed |
| --- | --- |
| 设备 | 连接状态 → 名称、型号和工程关联 → 档案、采集与历史 |
| AC / FIT-AP / AP 组 | 在线或组摘要 → 已采集利用率、身份和射频概况 → 组成员、来源及链路历史 |
| 端口 | 链路状态 → 速率/光功率和对端 → 端口变化、原始采样 |
| MESH | 链路状态 → 时间窗口径与对端 → 图表、原始日志及采样 |
| 任务 | 阶段与进度 → 时间、目标、失败数量 → 任务日志和逐设备结果 |
| 告警 | 严重度 → 当前范围与数据时间 → 阈值依据和历史 |

## Mini Monitor 方案

默认关闭，由用户从现有状态入口启用。建议先验证主窗内停靠，再评估可脱离工具窗。工具窗默认非置顶，用户最小化或关闭时与主窗生命周期解耦。拖动、键盘移动、恢复默认和紧凑模式应共存。保存显示器身份、相对工作区位置与 DIP 尺寸，恢复时核对当前工作区并在目标屏消失时夹紧到主屏。验收覆盖 100/125/150% 缩放、跨屏移动、拔屏、恢复及减少动效。

数据流复用当前局点、Backend 状态、Task Store、设备连接摘要、告警与无人值守状态。通过现有订阅或受控展示快照供给面板。隐藏后释放面板消费者，沿用各来源既有刷新频率。面板只读并使用规范路由回到主工作区。任务失败和关键告警显示文字，历史数据保留时间戳。当前为设计阶段。

## Electron 与提交

源代码 Electron 的隔离 demo 根为 `test-data/NetConsole/ui-design-evolution`。1920×1080 和 2560×1440 均为 CSS 内容视口，两主题每页截图与 JSON 在 Workspace `reports/tests/ui-design-evolution`。设备截图验证了 50 px 舒适行和 `blur(12px)`。设备详情鼠标拖动达到 360 px 并触发 Hover，键盘调整至 440 px、重置至 320 px、收缩至 48 px，关闭后焦点返回行内详情入口。运维工作台刷新、AC 展开出现两条利用率表、任务搜索输入、MESH 会话展开均有操作证据。演示局点本轮 MESH 会话为 0，任务缺少活动进度样本，满业务图表和任务结果详情待验。原生多屏和 DPI 待验。

| 模块 | 提交 | 已实施 |
| --- | --- | --- |
| 设备 | `e5b8980` | 状态胶囊、分级详情入口、实色/半透明切换和密度 |
| 运维工作台 | `7839f944` | 指标卡、已知总数内的在线设备占比和焦点 |
| AC/FIT-AP | `e29cfd70` | CPU/内存 Level Meter 和原值 |
| 任务 | `6c1264c6` | 进度密度、可访问名称和日志导航焦点 |
| MESH | `212480d3` | 分析上下文面层与键盘焦点 |

自动化定向 Vitest 186 项通过，Renderer 构建通过，有既有分块大小提示。未实装设备微趋势、更多告警及无人值守面板、通用透明主题或 Mini Monitor。产品级持久偏好、带数据趋势和多屏属于后续独立验收。
