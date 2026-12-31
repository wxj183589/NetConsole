# D23-02｜正式 Schema 候选审查

**状态：WAIT_SCHEMA_CANDIDATE / BLOCKED（正式独立分表候选尚未出现）；静态检查 PASS。** 这是门禁定位，不表示新 Schema、Repository 或 Product 已验收。

## 固定基线与方法

- 2027-01-01 首次实际远端 `nc-v2`：`b79cd3d007f6d615e7b3121d18fc2a1e10bfac16`（由主控 `git ls-remote github refs/heads/nc-v2` 核验）。
- W329 固定提交 `178f9914207b1a723ffeea1203a9143502e9f398`，W329 自身源码基线 `9d2b3510358de1e63dd688dca97a763170a42bbb`，不能误用为最新源码。
- D22 已交付 `49eaf964be63fcf5d14dbf27a6e9b3a346222147`，为隔离真实结构投影/合成四库契约结果，并非正式候选。
- 证据均以固定 Git object 的 `git show SHA:path`、`git grep -n ... SHA -- src apps`、`git diff --name-status` 和 SHA-256 字节摘要核验。不读取或写入现存数据库，不执行生产代码、DDL、初始化或重建。未获 ROG 指定独立候选 SHA，未检查其他活跃研发工作区。

## D23-02 七项候选条件

以下路径均相对 `nc-v2@b79cd3d007f6d615e7b3121d18fc2a1e10bfac16`，源码位置由 Git blob 固定。PASS 仅代表对应证据存在，未实现项目不能由设计文档证明。

| 条件 | 实际源码证据 | 裁决 |
|---|---|---|
| 1. `fit_ap_devices` 实体 DDL | `src/netconsole/repositories/v2_integer_foundation.py:1375–1398` 仅见 `devices`、`fit_ap_ac`；全量固定 Git `grep ... -- src apps` 无 `fit_ap_devices` 字符串，无对应 CREATE TABLE 定义。 | BLOCKED；没有新 AP 主表 |
| 2. 普通 `devices` 独立模型 | foundation :1375–1381 普通表 kind CHECK 仍允许 fit_ap；:2527 register_device；:2557–2573 save_device 仍是旧 kind 合同。 | BLOCKED；混合实体模型未退出 |
| 3. Repository/API 分离 | `src/netconsole/repositories/v2_persistent_fit_ap_discovery.py:166,182–183` 先验证 AC 后以 `_insert_device_with_addresses(...,"fit_ap",...)` 写普通 devices 主表，再写 fit_ap_ac；`v2_integer_catalog.py:500,576` AP inventory FROM fit_ap_ac JOIN devices；`src/netconsole/backend/v2_persistent_catalog.py:213–245` 设备列表仍接受 kind=fit_ap，:352–379 有专用 AC 无线导出、:484–523 detail 内嵌 AP。专用路由存在，但底层实体未拆分，不能算独立 Repository。 | PARTIAL |
| 4. AC/AP 归属约束 | foundation :1394–1398 双 FK 仍指向 devices，且 `CHECK(fit_ap_id <> ac_id)`；`src/netconsole/core/v2_static_snapshot_validation.py:989–997` 要求双实体都在 devices，数值不相等且 kind 对应。新独立域相同数字合法，这些旧条件不能原样使用。 | BLOCKED |
| 5. FIT-AP Radio/WLAN 子资源 | fixed grep 无 `fit_ap_radios` 或 `fit_ap_wlans` 新 DDL；foundation :465 是 MR Radio statistics facts、:644 是 MR dispatch radio，均不是 FIT-AP 父链。现有无线 API 和资源 JSON 不能证明 Static AP→Radio→WLAN 关系。 | NOT VERIFIED |
| 6. Dynamic/Tasks/History 适配 | foundation :1139–1166 optical current 含 fit_ap_id/ac_id/address_id，但没有独立 AP 实体；:1228–1253 AC 级 current/facts 以 ac_id 与 resources_json 表示。:297–339 Tasks admission/History index 为旧 device_id/address_id/role，非 SYSLOG 必填，SYSLOG 合法五 NULL；:619–631 optical batch 中 ac_id != device_id；:1439–1447 source binding 仍指向 devices。 `v2_persistent_fit_ap_target.py:12–34` 拒绝 AC/AP 同号及源不同，:37–63 JOIN 两个 devices 及 AP management_addresses，执行主体与观察对象/源仍未拆分。 | PARTIAL（旧骨架存在，typed AP 目标未实装） |
| 7. 初始化/重建入口 | foundation :59 schema version 3，:3032/3037 initialize_integer_site/from_snapshot，:3051 _build_integer_site 仍为旧基础 DDL。 `src/netconsole/application/rail_transit/v2_integer_persistent_bootstrap.py:88–145` Windows fresh root operator 校验快照摘要、preflight、stage、完整站点核验、no-replace、READY marker；:347–356 对非空根、已有 marker/site 明确拒绝。 `src/netconsole/storage/v2_persistent_bootstrap.py:105` pin_persistent_windows_root。现存机制不是新独立分表候选的初始化/重建入口，不能据此操作现有正式根。 | PARTIAL（旧 fresh 入口）；新候选 BLOCKED |

**不能以通用设备 API 过滤 FIT-AP、独立 “fit_ap_*” 业务附表、旧 UUID 兼容实体或 W329 设计文档来替代实际 `fit_ap_devices` 物理主表与完整消费者引用。**

## W329 增量对照

W329 提出普通设备和 AC 留在 devices；FIT-AP 独立整数主键，Radio/WLAN 父链，仅跨域携带类型/明确列名，不额外引入 CONTROL、全局高水位、Anchor、第二签发或登记表。与用户最新指令和 D22 结论一致。W329 旧基线至当前 b79cd3d0 存在其他真实生产增量，例如 AC 工单停止恢复、MR/WMESH 和 Syslog 业务、整机传输方面的文件变化；本轮针对上述七项的核心 DDL、目标、Catalog、Discovery、验证及 bootstrap 文件逐项 diff，均未变化。不得把早期业务进展记作新模型落地。

W329 文档中 Dynamic Optical 的独立 AP FK 意图应在未来实施时明确为 **跨文件应用约束**（Static 与 Dynamic 属独立 SQLite 文件，不能依赖原生跨文件 FK）；同一 Static 文件内的父子关系可 FK/trigger 强制。新 AP 观测 IP 取真实 AC 清单当次观察，不能因旧地址字段缺失伪造 endpoint。W329 提案里的旧历史/兼容考虑不能扩大本轮范围：不迁移 V1/V2 历史，不开展 DHCP 周期，不维护旧 API 双栈。

## 接到候选后的门禁

ROG 应先交付 **完整 commit SHA + 独立 DDL 版本及官方初始化/数据写入入口**，并说明表名/字段/主键、typed target 形状与 scope/owner 语义。Dot 再做以下顺序，不自行设计正式 Schema：

1. 核对候选 object、DDL 及 Repository/初始化入口实际源码，核实文件路径/明示隔离测试根。
2. 仅 fresh VLAB 使用官方候选初始化/写入方法；D22 保全的两站脱敏数据由 D23 准备工具接入。不使用旧混合库做迁移。
3. 逐站核对普通设备/AP 分类、1633 AC→AP 关系与同数字负例；退役/CRUD 隔离、Radio/WLAN 父链、光衰 typed target、四库绑定及实际冷读。
4. 真实现场缺失的 optical/Radio/WLAN/Raw 继续 NOT VERIFIED，不生成真实数据。合成契约只计 FOUR_STORE_CONTRACT，不宣称 Product。
5. 独立输出候选 SHA 下的 DATA_ADAPTATION、ISOLATED_DATABASE、FOUR_STORE_CONTRACT、PRODUCT_PERSISTENCE、WINDOWS_PRODUCT、FIELD_VERIFICATION 状态；任何缺少对应证据的项保留 WAIT/NOT VERIFIED。

当前正式候选未出现，停止于准备阶段。没有运行正式初始化、数据导入或候选 DDL；D22 原型证据原样保留。

## 固定 Git blob 指纹

| 文件 @ b79cd3d007f6d615e7b3121d18fc2a1e10bfac16 | SHA-256 |
|---|---|
| src/netconsole/repositories/v2_integer_foundation.py | f5546fcee4eca16b9e681bc57cf5549a556333995e15b67a4a1ba1d9e758aa39 |
| src/netconsole/repositories/v2_persistent_fit_ap_target.py | d04485900ba26ab5574a2f55f9bbffb5475a57b434286392aaf9cd54bcae139c |
| src/netconsole/repositories/v2_integer_catalog.py | 2f506b285c441427ea7bea1fa67d2252d4315037527822e48d2d870aa3afd0a2 |
| src/netconsole/repositories/v2_persistent_fit_ap_discovery.py | 07c0efa8670c17e6da039e56540cb113d6bc9e24f392c24839e07944a90362f9 |
| src/netconsole/backend/v2_persistent_catalog.py | 7311bf1aca47ca7f55606ac785afdf78ad2b86b0ca559aef3508d765eb0fcbbd |
| src/netconsole/application/rail_transit/v2_integer_persistent_bootstrap.py | eefba3bb0f3018fa72ef23d1ce0538aa4a0bd1cc9cad3c08a1fbd7d9ef8b7422 |
| src/netconsole/storage/v2_persistent_bootstrap.py | 5b852bc7672c9c2596c9f0a2ceb26e60b565fedbe98dc111e9dcff460574d607 |
| src/netconsole/core/v2_static_snapshot_validation.py | ec3dd6bcb8be02132c11abb1af4098ea548783f9c3ce40f9ef9847821b239df4 |
| src/netconsole/backend/api/ac_management_router.py | e44961c93b3b557aed5325245f523ae32fb2aba76219a0003118dba184200b4c |

| W329 Git blob @178f9914207b1a723ffeea1203a9143502e9f398 | SHA-256 |
|---|---|
| W329_EXECUTIVE_SUMMARY.md | 6cc0830c495c252f046fb8af5b5b5840be86b1f376814dc5148aea964815738f |
| W329_DATABASE_SPLIT_IMPACT.md | a235cd7dd26a4ac6a291c14516f8fb58b1a633bfd9157cd838e5e9b67f1f92a5 |
| W329_FOUR_STORE_REFERENCE_AUDIT.md | 817a86a8bd52a758bd88de3548f532e3dd34f2302475cef28e338df231390590 |
| W329_API_RENDERER_BOUNDARY.md | f43893d00da1962aafe1bf15d2abda751ee98ded69e88fe1e970dc698192a05a |
| W329_CURRENT_FIT_AP_CODE_INVENTORY.md | 37961be7f53f6d77323369ec40ae01e7fa99c5d66d576fea3359941d7e001919 |
| W329_ROG_IMPLEMENTATION_RISKS.md | ea54e77bac83598b2b2f259990b58bcd5d533fe177e731ff5ded1f9e365f5aa7 |
| W329_TEST_REPLACEMENT_MATRIX.md | 52ea9b23a75bea20af739be103517c8d1fd422b400de3e9fa6f3e9e5d6b23851 |

**结论：WAIT_SCHEMA_CANDIDATE。** 本阶段不重做 D22、不开启现场设备、不修改正式数据、Schema 或 Git 引用；待实际候选 SHA 与明确官方入口到达后再推进隔离适配。
