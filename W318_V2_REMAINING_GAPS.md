# W318｜V2 剩余缺口与决策清单

结束审计基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`；起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`。以下是可直接拆分的缺口，不是生产代码修改。

## P0 / P1

| 编号 | 缺口 | 证据 | 责任/依赖 | 状态 |
|---|---|---|---|---|
| P1-01 | FIT-AP 仍在 `devices.kind='fit_ap'` 中，未形成独立 `fit_aps` 实体 | `src/netconsole/repositories/v2_integer_foundation.py` 的 Static DDL | ROG/公共 Schema；需先冻结身份契约 | `BLOCKED` |
| P1-02 | FIT-AP assignment/MAC/address period 与“IP仅最新观测属性”边界未冻结 | `fit_ap_assignment_periods`、`v2_persistent_fit_ap_mac_periods.py`、资源 route | ROG/产品决策；不能自行删除 | `PARTIAL` |
| P1-03 | 普通 device API 与 FIT-AP 写入口在代码层共享 `/devices*` | `v2_persistent_catalog.py` device routes、Renderer inventory APIs | ROG/Product boundary | `PARTIAL` |
| P1-04 | 当前 SHA 未执行十类 Product 四库闭环 | W313 matrix、当前本轮未运行 | ROG 验收环境 | `NOT VERIFIED` |
| P1-05 | Syslog TCP/UDP 长驻 owner 的双协议停止、异常退出和资源为零证据不足 | `v2_product_runtime_syslog.py` | ROG/Windows Product | `NOT VERIFIED` |
| P1-06 | Gate C 同源 Electron/Windows/V1 保全/现场停用未闭合 | `V2-V1-Runtime-Isolation-Acceptance.md` | ROG/现场负责人 | `PARTIAL` |
| P1-07 | F200 H3C 当前代码已有年份/hostname/历史事实修复，但全量 9,693 报文复测和完整分支集成不能由 14/14 G0 替代 | `4e326890e` parser/history changes、H3C tests、W313 report | ROG/Golden data | `PARTIAL / NOT VERIFIED` |
| P1-08 | 未集成 A188/B214/C192/C193/D194/E211/F200 需精确 SHA 复核 | W313 integration audit | ROG integration | `NOT VERIFIED` |

## P2

| 缺口 | 影响 |
|---|---|
| Radio/WLAN Static 与 Dynamic 分层未最终冻结 | AP 详情、资源历史和重建规则可能分叉 |
| 跨 SQLite 文件无数据库级 FK | 需要一致的应用级 identity/replay 校验 |
| W317 初始化 CLI/Windows runbook 尚未由主线实现 | 新 `dev-v2` 不能据设计文档宣称可执行 |
| Golden/Field 证据缺少当前 build 绑定 | 历史样本结果不能自动升级 |

## ROG 可直接拆分的任务

1. **FIT-AP ER 模型冻结**：独立 `fit_aps`/Radio/WLAN 表、ID 分配、普通 device API 拒绝 AP、四库引用元组。
2. **FIT-AP 四库对账**：AP 改 IP、同 IP 双 AP、换机、退役、predecessor 缺失的 Product 测试。
3. **Product 十类 smoke**：当前 SHA 每类至少一个正式入口，输出 Task/Raw/Facts/Current/History evidence bundle。
4. **Syslog lifecycle**：TCP/UDP 各一轮、部分 bind 失败、单源停、全局停、Electron 退出、句柄/socket 快照。
5. **集成回归**：逐项核实 A188/B214/C192/C193/D194/E211/F200 的 merge/integrated/verified，禁止 patch-equivalent 混称原提交。
6. **H3C Golden 重放**：按 parser 版本核对 9,693 报文，分离 G0 解析通过、G1 业务结果和 Product 入口证据。
7. **新库初始化**：在隔离 `D:\NetConsoleData-dev-v2` 执行 W317 runbook，SQLite >=3.37，保存 manifest/quick/FK/identity 证据。
8. **Gate A/B/C 复核**：以集成 SHA 为唯一产品证据，补 Windows/Electron/现场缺口。

## 增量回读后的状态调整

`4e326890e` 已使 H3C RFC3164 年份/hostname 和历史事实兼容从“旧主线明显缺陷”进入“当前代码有修复、全量 Golden/Product 未证”状态；它没有使 Gate A/B/C 自动变为 PASS，也没有闭合 W314 要求的独立 FIT-AP 数据实体。

## 不应重复开发

- 不再另建第二套 Scheduler/Owner/CollectionEngine。
- 不因共享调度器存在而重做所有业务路由。
- 不用 V1 数据库迁移替代新 FIT-AP 模型。
- 不把历史 Gate B/A 报告的 PASS 复制成当前 SHA 通过。
- 不用单元/Parser/ASGI 结果冒充 Product/Electron/Windows/Field。

