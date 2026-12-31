# D23｜ROG 正式 Schema 候选接收及验收清单

状态：**READY_FOR_SCHEMA_CANDIDATE；正式候选 WAIT_SCHEMA_CANDIDATE / NOT VERIFIED。** 当前第一次远端回读 nc-v2 `b79cd3d007f6d615e7b3121d18fc2a1e10bfac16`，D22 证据 `49eaf964be63fcf5d14dbf27a6e9b3a346222147`；W329 `178f9914207b1a723ffeea1203a9143502e9f398`。固定源以 D23_SCHEMA_CANDIDATE_REVIEW.md 和实际后续候选回读为准。

本轮不代 ROG 实施。两业务表独立 PK，可出现同数字，AC 属普通设备同时为 AP 管理主体；Radio/WLAN 为 AP 子资源；跨域引用显式实体类型、站点和父归属。新数据库，不迁移 V1 历史、不重建正式根、不研究 DHCP 地址周期、不开复杂全局签发/CONTROL 工程。只保留必要正确性和证据恢复，不设非必要工程门禁。

## 1. 启动候选核证的输入（等 ROG 明确）

| 必须交接 | 验证方式 |
|---|---|
| 正式候选完整 SHA、分支及可读取对象、候选范围 | 远端 SHA 重新读回；固定 git object，不假定当前仍旧 |
| Native Schema/Repositories/typed target、init/rebuild 入口、schema version | 仅审查实际存在代码/DDL；确认 devices 无 FIT_AP、fit_ap_devices 独立 PK、AC FK/类型约束及子关系，四库引用 |
| 安全、明确的隔离数据根及允许的正式入口/命令 | 路径必须新且隔离，非 D:/NetConsoleData-dev-v2、V1、现场原始资产；不得自动覆盖/改写正式数据。真实产品才由 ROG 执行授权命令 |
| D23 已准备的数据适配输出/manifest、来源摘要、预期字段与候选列/入口映射 | 候选 schema/字段不同则明确调整适配器，不写另一套 DDL。候选入口/数据映射不明则等待，不猜 |
| 合成契约 fixture 与真实资产分别记录; Raw 表示层/来源、实际回包 SHA、Windows 进程/日志 | 未授权或无原始证据的项目保持 UNKNOWN/NOT VERIFIED，不造现场结果 |

## 2. 实际候选验收顺序

| ID | 层级 | 核对与最小可观察结果 | 本轮 |
|---|---|---|---|
| R0 | CODE / candidate check | 存在真实 split DDL + Repository + API/typed consumer + init route，新旧范围明确；不是 PR 名称/测试资产/文档或 raw SQL 示例 | WAIT_SCHEMA_CANDIDATE |
| R1 | DATA_ADAPTATION | D22 已核两站 117/683、76/950，两站各3 AC，1633关系逐边 exact，源哈希不变；新候选独立字段适配与匿名测试 ID 映射可追溯 | READY；候选未运行 |
| R2 | ISOLATED_DATABASE | 使用正式候选初始化新隔离根，装入上述结构；PK/FK/typed parent/null 约束、integrity check、行数/关系逐项；允许两表同号，普通 AP kind/错误域/错误父拒绝；零子 AC 合法 | D22 原型证据 PASS，候选 NOT VERIFIED |
| R3 | ISOLATED_DATABASE | Ordinary CRUD/batch/import/retire/archive 边界，AP delete/retire 不误删 AC，AC 有子时识别并按正确策略处置；AP 未观察不自动退役；检查前后实体/归属/历史计数 | D22 fixture 层负例证据，实际候选未验证 |
| R4 | FOUR_STORE_CONTRACT | Tasks actor=AC，subject=AP 或明确 scope，source/session/generation 与 Raw/Facts exact；Dynamic 光衰/在线/Radio/WLAN 父链与证据；History 保存原 owner/time/locator、UNKNOWN 不晋升、SITE SYSLOG 合法 NULL；真实与合成分档 | D22 44项合成通过，候选 NOT VERIFIED |
| R5 | ISOLATED_DATABASE / cold read | 关闭全部写者后新连接或独立进程只读检查候选四库 integrity/FK、typed join、父关系、Raw/receipt/fact/current/history 对账；预期快照与文件摘要齐全；脚本正确不等于生产重启 | READY；实际候选冷读 NOT VERIFIED |
| R6 | PRODUCT_PERSISTENCE | ROG 真实 Product API/Owner/Task 执行 AC inventory、原始证据封存、Facts/Current/History 持久化；错误、停止、重投影与历史冷读不重复，旧结果不覆盖；实际源码 SHA | NOT VERIFIED |
| R7 | WINDOWS_PRODUCT | Windows 原生正式入口→采集→停止/排空→关进程→独立冷启，数据/连接/句柄/线程资源真实证据；不重复打包，不以构建、测试数量替代 | NOT VERIFIED |
| R8 | FIELD_VERIFICATION | 真实现场 AC/AP 采集及最新 IP 观察、光衰、Radio/WLAN 原始返回、数据量及业务语义；必要许可和安全条件；缺样明确留空 | NOT VERIFIED |

原型/D22 的完整性证明仅支持相应原型层，不能把 R2–R8 统一叫“通过”。真实数据完整性与合成 provenance 都分别核证。D23 Golden 19/21/0 未升维，G2 需要逐项正式 Product 真证据及 ROG 验收授权。若 candidate 初步出现但缺正式 API/来源绑定/跨库语义，能在安全隔离目录验证单层则单独记录，缺层仍 BLOCKED / NOT VERIFIED，不新造 Schema 代替。

## 3. 本轮明确未执行的工作

未写入正式数据库、未建立 DDL/生产 Schema、未运行候选、未连接真实设备、未递交 G2、未生产故障注入、未重复 D22 或 D13 原始扫描。光衰、真实 AP Radio/WLAN、实际 AC 采集命令响应及 Product 停止/重启证据不足时，显示 NOT VERIFIED。无需用户再授权日常只读核查；实际候选仍等待 ROG 提供准确 SHA 和新库入口证据。

## 4. 证据索引

- D22 ROG 清单固定 blob `49eaf964be63fcf5d14dbf27a6e9b3a346222147:dot/reports/d22/D22_ROG_ACCEPTANCE_CHECKLIST.md` SHA `e7639f82cedc85e7c0c96a8d235e6ac8ccbc7cb245e4b2f4b7576095768b4151`，复用不重跑。
- W329 test 替换矩阵 `178f9914207b1a723ffeea1203a9143502e9f398:W329_TEST_REPLACEMENT_MATRIX.md` SHA `52ea9b23a75bea20af739be103517c8d1fd422b400de3e9fa6f3e9e5d6b23851`。对旧测试“存在”不得算本轮 PASS，候选出现后仍验证实际正式入口。
- D23 本轮实际交付：[Schema 检查](D23_SCHEMA_CANDIDATE_REVIEW.md)、[真实结构适配](D23_REAL_DATA_ADAPTATION.md)、[四库验证](D23_FOUR_STORE_VALIDATION.md)、[冷读准备](D23_COLD_READ_VALIDATION.md)、[Golden](D23_GOLDEN_COVERAGE.md)。

最终裁决：先完成候选接收条件，再使用本轮准备的核验资产。不要让等待正式 Schema 触发重复历史审计、另造新 DDL、扩展身份签发机制或提前宣称 Product 交付。
