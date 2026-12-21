# NC-V2-DATA-SAFETY-AUDIT-001 — 数据安全审计（数据根/TEST 隔离/轻量包/整站复制/路径穿越/回滚）

基线：`nc-v2@0e4e5f5f4ebb20ae5d79cf6dc61e7a19297`。范围限于仓库逻辑与规则；不判断 ROG 本地目录合规，不建议绕过任何门禁。

## 一、TEST 与正式隔离（机制存在，正式形态未闭合）

- 整数 foundation：`IntegerSite._scoped()`（`v2_integer_foundation.py:227`）强制 TEST 运行时；Shadow 四域用独立 JSON/SQLite 目录且强制 DELETE journal（`v2_shadow.py:276`）；Ground wiring 仅 TEST + `disabled` 模式接线（`backend/api/main.py:501-512`）。隔离机制本身严密。
- 但隔离的另一面是：正式产品形态（NC-AUD-001）与整数 chain（NC-AUD-003）均未落地，故「隔离正确」尚不能兑换为「正式安全」。风险点在接线时刻：一旦把 TEST 上限 schema（NC-AUD-005）、Catalog 互斥门禁（NC-AUD-012）原样带入正式链，将把夹具约束固化为生产约束。

## 二、数据根与共存（NC-AUD-006，P2/E2）

`core/data_root_configuration.py` 推荐根硬编码 `D:\NetConsoleData`、注册表键 `SOFTWARE\NetConsole\DataRoot`（V1/V2 共名）；持久 V2 仅认 `netconsoledata-dev-v2` 目录名（`storage/v2_persistent_bootstrap.py:15`）。RC 身份文件（`apps/desktop_electron/build/rc-test-identity.json`）另立 v2rc appId 与命名空间，但 `prepare_rc_stage` 生成 `buildEnabled=false` 的阻塞后端桩，`rc-packaged-identity.mjs` 的 `matchesClosedRcPackagedPair` 要求精确字段匹配且明确不得授权打包启动——共存安全目前只停留在未接线的契约上。RC1 前必须完成双装矩阵（见发布专项）。

## 三、轻量包语义不足以支撑多机基础资料导入（NC-AUD-050，P1/E1）

`core/v2_integer_light_pack.py`：`MAX_PACK_BYTES`（9 行）与 `MAX_CHANGES`（10 行，2000）双限，`decode_device_light_pack`（120-142 行）的 `DeviceChange` 仅 `name|retire`，upsert 的 fields 必须恰等于 `{name}`；组织/地址/端口/FIT-AP·AC 关联/车辆等基础资料无包内表达。完整交换实际依赖 TEST foundation 静态快照（投影上限 50k 行/16MB）与开发态 catalog 导入。按既定多机流程「主机建局点 → 导出新版轻量包 → 从机导入基础资料 → 从机独立采集」，第 2–3 步在整数链无法完成（从机缺地址/端口事实源）。建议冻结轻量包 v2 语义（实体全集、整数 FK、revision/代次、幂等与冲突暂停），包体模型按千设备/万地址实测，必要时分块替代 1MB 单包。既定暂缓项（增量同步/自动合并）不在此列。

附加观察（E1）：包摘要为内容校验而非发送者身份证明，多机导入的来源可信度需靠传输流程而非包内字段；`decode` 只解码不应用，应用方须显式走冲突暂停（矩阵 PC-22 的结构暂停口径与此一致）。

## 四、ZIP 导入路径安全良好，但总量无上限（NC-AUD-051，P2/E1）

`services/file_contract.py:310-320`：`validate_zip_names` 拒绝绝对路径与 `..`，`safe_extract_zip` 解压前逐成员 `resolve()` 归属校验；全仓唯一 `extractall` 调用在此受控路径内。缺口在资源维度：无成员数、总未压缩大小、压缩比、单成员上限与磁盘剩余预留校验；恶意/损坏包可在解压前即以高压缩比耗尽低配机磁盘。在同机可信场景风险低，在多机交换正式交付后为真实威胁面。建议导入前联合判定并在解压前拒绝，流式解压不得整包入内存；Windows 路径形态（反斜杠/盘符）需专门断言。

## 五、整站复制一致性（NC-AUD-052，P2/E3）

良好实践确认：`services/site_storage.py:3840-3865` `_finalize_site_databases` 导出前 checkpoint(TRUNCATE) + journal DELETE + 删 wal/shm，文件枚举排除 wal/shm/tmp/lock。未证项：复制期间原局点写入靠存储锁与授权范围而非数据库级快照约束；复制中途崩溃的恢复语义、副本 Raw 与注册表一致性需运行验证（E3）。既定流程「停采→安全排空→完整复制 Data→主机打开分析」应产品化为一键安全复制（非指导用户裸拷运行中目录），复制后自动 `quick_check` + 注册表-文件对账。

## 六、持久目录准入（NC-AUD-053，P2/E1）与回滚面

`storage/v2_persistent_bootstrap.py:15-40`：Windows NTFS、卷/文件 ID 钉扎、无 reparse、ACL 检查与操作者回执目录；非 Windows 直接拒绝。安全模型强，但 Linux CI 不可执行该子系统（持久准入逻辑变更只能在 Windows 真机回归，漂移风险与 NC-AUD-061 叠加）。回滚面：正式库替换维护入口（`production_database_maintenance.py`）同时要求维护锁与运行时静止并核验后替换——设计审慎；矩阵 M29 自述「未证明正式数据库升级/回滚」，与代码一致（入口存在 ≠ PC-30 回滚矩阵完成）。建议把平台无关策略（路径角色/回执格式）下沉纯函数供 Linux CI 覆盖。

## 七、结论

数据安全子系统（路径校验、隔离门禁、准入钉扎、维护替换）的局部设计质量高于平均水平；未闭合在三处：轻量包语义（NC-AUD-050，G6 阻塞）、ZIP 资源上限（NC-AUD-051）、整站复制的运行时一致性证据（NC-AUD-052）。三者均须在 RC1 前以运行证据关闭，不接受以代码存在代替验收。
