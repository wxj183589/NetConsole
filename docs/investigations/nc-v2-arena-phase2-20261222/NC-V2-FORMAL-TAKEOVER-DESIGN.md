# NC-V2-FORMAL-TAKEOVER-DESIGN — AR-02 正式产品最短接管路径

分析 SHA `f0287d829b6588a60ef04892c9faabcdf6bbb6b5`。证据 E1（源码调用链）为主，Windows 验收缺口标 E4。

## 一、五条调用链（精确到装配入口）

### 链 A：当前 V1 正式调用链（打包产品实际运行）

`apps/desktop_electron/src/main/entry.ts`（argv 分发，无 catalog 标志走 legacy）→ `scripts/persistent-catalog-launch.mjs:11-16` 默认 legacy → Backend `create_app`（`backend/api/main.py:595-700` 急切装配全部服务）→ 各业务旧服务（`supervisor.py` 无人值守、`syslog_runtime.py`、`device_task_service.py`、`h3c_collect_service.py`、`raw_capture.py`）→ 正式多库（`devices.db` UUID 主键 / `tasks.db` / ground 库）→ Renderer（`stores/tasks.ts` WS+REST 轮询模型）。V2 数据根被 `reject_legacy_desktop_on_v2_root`（`core/runtime_environment.py:168-171`）拒绝。

### 链 B：V2 开发态调用链（dev catalog 窗口）

`entry.ts` + `--v2-persistent-catalog`（仅未打包、标志在末尾）→ `persistent-catalog-entry.ts:18`（`app.isPackaged` 门）→ `repositories/v2_persistent_catalog.py` 只读分页目录（要求无 journal + 回滚格式，112-155 行）→ Static 只读读回。无写入链。

### 链 C：V2 TEST 调用链（隔离窗口）

`*TestApplication` 形态 → `backend/api/main.py:501-512` 门禁（RuntimeMode.TEST + `NETCONSOLE_COLLECTION_MODE=disabled` + 围栏 reader）→ `application/rail_transit/v2_ground_wiring.py:189/197/206`（工厂自述 TEST startup only）→ `core/v2_collection_engine.py`（实例级并发 2、逐条确认落盘）→ `v2_integer_*` TEST 存储（`repositories/v2_integer_foundation.py`，`IntegerSite._scoped():227` 强制 TEST）→ 整数 Raw/Facts 回执。新增（f0287d8 起）：`v2_integer_trackside_switch.py` TEST 证据链 + `electron_integer_switch_lldp_read.py` 只读查询——仍 TEST 限定。

### 链 D：V2 候选正式调用链（基线局部存在）

`device_task_service.py:686/866` 的 `lldp_v2_port` 可选注入、`mesh_link_refresh_service.py:240-264` 的 `v2_capture` 可选注入——接口在正式服务内，但正式装配从不传参，运行时恒落回旧链。此即「组件存在、正式链未通」的精确形态。

### 链 E：目标 V2 正式调用链

独立 V2 产品身份（appId/注册表键/数据根，TASK-11）→ Electron 正式入口 → `create_app` 分阶段装配（壳先行，NC-AUD-028）→ 统一引擎正式接线（TASK-05）+ 宿主预算权威（TASK-02）→ 四库整数 schema（TASK-10）→ Raw 台账落盘（TASK-04）→ 统一生命周期（TASK-03）→ Renderer 事件增量模型。

## 二、为什么已实现的 V2 组件进不了正式产品（7 问作答）

1. **门禁三连锁**：打包分发默认 legacy（链 A）+ V2 根拒绝正式 Desktop + 整数运行时要求 TEST——三重门使任何安装包都到不了 V2 链（NC-AUD-001）。
2. **装配点缺失而非组件缺失**：`MeshLinkV2Capture(`、`SwitchLldpV2Port(` 生产零构造；正式服务只有可选注入位（链 D）。
3. **键体系未切换**：正式库 UUID 主键与 B01 UUID 契约使 V2 组件的整数键无落点（NC-AUD-002/003）。
4. **读写共存未定义**：catalog 只读门禁与写入事务互斥（NC-AUD-012），接线前必须先定方案。
5. **预算无权威**：正式链的并发模型与引擎实例级信号量不在同一账本，接线即叠加失控（NC-AUD-010）。
6. **身份/版本未分叉**：`APP_VERSION=1.5.29`、共用 appId/注册表键使 V2 制品无法共存分发（NC-AUD-060/006）。
7. **TEST 夹具约束在正式候选 schema 内**：8/128/1000 上限须先移除（NC-AUD-005），否则正式链首跑即撞墙。

## 三、逐业务接管矩阵（摘要，详见 CSV BIZ-01..16）

每业务的正式入口、V2 组件、缺失接线、DB/UUID 依赖、最小修改面、顺序、冲突与验收已结构化入 `NC-V2-TAKEOVER-MATRIX.csv`。要点：

- **首个正式端到端闭环选 QuickPing（BIZ-03）**：隔离链已有真实 fping 回执与停机排空证据（矩阵 PC-11），缺口最小（正式构造点 + TASK-08 加固），且与预算权威联调面最小。
- **Syslog（BIZ-04）与 QuickPing 同批双通道**，共用 wiring 门禁改造（TASK-05），partial 状态化（TASK-19）。
- **Static/组织（BIZ-01/02）是所有域的前置**：整数主键切换（TASK-09/10）必须在交换机/AC（BIZ-06/08）之前，否则新链仍锚 UUID。
- **M34/车辆质量**不在接管路径内（BLOCKED，待真实 V2 现场数据）。

## 四、最短实施路径与关键依赖图

```
TASK-27 基线表 ─┐
TASK-01 产品形态 ├→ TASK-11 身份分叉/双装 → 内部体验版可分发
       └→ TASK-12 Catalog 共存方案 ─┐
TASK-02 预算权威 ───────────────────┤
TASK-09 整数键切换 → TASK-10 四库落库 ┤→ TASK-05 双通道接线 → TASK-13 交换机 → BIZ-08 AC（RC2）
TASK-04 Raw台账（独立先行）         │
TASK-07 任务单实现 → TASK-06 事件批量 ┘（并行性能批）
TASK-03 生命周期统一（体验版后段，TASK-05 双通道先用现行运行时适配）
```

关键路径：TASK-01 → TASK-02 → TASK-05 → TASK-13。TASK-04/06/07 不在关键路径上但属 RC1 性能门，与接线批并行（文件面基本不交叠）。

## 五、内部体验版最小安全交付范围

可分发定义（TASK-01+11 完成后）：独立数据根（dev-v2 命名空间）、Syslog+QuickPing 正式链两通道、Static 只读目录（或共存方案落地后可读写）、任务中心走新单实现（TASK-07）、Raw 台账（TASK-04）。明确**不含**：交换机/AC 正式采集、历史回放新链、多机回传、安装包签名（允许无签名，但须过双装矩阵）。制品命名须为「内部体验版」，不得使用 RC1。

## 六、重复装配与过渡层清理点

- `create_app` 的 TEST 门禁（main.py:501-512）在正式接线后降级为测试专用路径，不再删除——正式装配与 TEST 装配共用同一业务构造工厂，仅替换外部依赖与数据根（AR-15 原则）。
- 双任务列表、双运行时在接管验收后按 PR-06/09 退役（条件见清单），不预建第三套。
- `v2_shadow`（PR-15）与 foundation 的关系须先定性（不可替代证据仅回滚格式兼容），再决定保留/合并，禁止继续双轨演进。
