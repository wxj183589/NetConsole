# W324｜FIT-AP 产品验收计划

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

## 1. 前置条件

- ROG 已决定并实现独立 FIT-AP Static schema；
- 使用隔离 `D:\NetConsoleData-dev-v2`，不连接 V1；
- 四库 schema/version、Raw root 和 manifest 已记录；
- Windows Electron/Backend build ID 与 Git SHA 一致；
- SQLite >= 3.37.0；
- 已准备无 AP、单 AC 多 AP、多 AC、冲突、缺失/恢复的核证 Golden 样本；
- 采集/任务公共契约和正式 Product API 名称已冻结。

## 2. 分阶段执行

### Gate 0：Schema smoke

检查独立 `fit_aps`、AC FK、Radio/WLAN FK、唯一约束、普通设备不含 AP kind、删除保护和四库 identity validator。记录 CODE/TEST 证据。

### Gate 1：Repository/Product

通过正式 Product API：建 AC、发起盘点、保存 Raw、确认 AP、列出/查看 AP、查询光衰和历史。验证普通 devices API 拒绝 AP 操作。检查四库/Raw 对账，而不是只检查响应 JSON。

### Gate 2：UI/Electron

在 Electron 正式宿主中：从 AC 进入无线管理，查看 AP 列表/详情/光衰/历史；检查加载、空、失败、冲突和 Raw-only 状态；确认普通设备页面没有 AP CRUD 入口和批量误伤。

### Gate 3：生命周期/恢复

验证重复盘点、单 AP 缺失、恢复、AC 归属变化、停止、排空超时、Writer/宿主异常退出、冷启动 recovery、旧 generation 保护和资源释放。

### Gate 4：Golden/Field

Golden：原始 AC 输出 hash、解析器版本、expected 由独立核证。Field：真实 AC/AP 设备或现场样本。模拟/Golden 结果不能冒充 FIELD。

## 3. 通过规则

只有在所有前置条件满足、关键正向和负向场景通过、四库/Raw 对账通过、Electron/Windows 证据完整时，才能标记 Product acceptance PASS。缺少 Windows/Electron/Field 时最多标记 `PARTIAL` 或 `NOT VERIFIED`；源码/单测不能替代这些层级。

## 4. 证据包

每次验收保存：Git SHA、build IDs、Windows 版本/DPI、数据根、manifest、请求/响应脱敏日志、task/session/generation、Raw hash/路径、四库查询结果、页面截图、进程/socket/句柄释放记录、失败/跳过原因和环境信息。

## 5. ROG 责任切片

1. 决策 FIT-AP 独立 Static schema 和四库引用契约；
2. 提供正式初始化/健康检查入口；
3. 将普通设备 CRUD 与 AC wireless AP API 分离；
4. 迁移当前 repository/target/历史消费者；
5. 提供 Product/Windows/Electron 运行证据；
6. 复核并执行 W324 正负向测试候选。
