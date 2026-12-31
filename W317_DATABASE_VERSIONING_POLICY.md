# W317｜数据库版本策略

## 1. 版本层次

本轮起始审计 SHA 为 `9d2b3510358de1e63dd688dca97a763170a42bbb`，结束回读 SHA 为 `4e326890e7ac56a7f28178f9f6d227afa01e189b`；增量提交未改变版本层次或 STRICT 要求。

V2 新库至少记录三层版本：

| 层 | 记录位置 | 作用 |
|---|---|---|
| Root format | `config/storage-manifest.json` | 根目录布局、installation_id、产品兼容范围 |
| Store schema | 每个 SQLite 文件的 schema metadata/manifest | Static/Dynamic/Tasks/History 各自结构版本 |
| Payload/evidence | Facts/History/Raw receipt | 记录解析器、协议和证据格式版本 |

版本必须是整数/可比较的明确值，并与 Git SHA、Build ID、SQLite runtime 共同写入初始化/升级证据。

## 2. 迁移规则

1. 新 `D:\NetConsoleData-dev-v2` 从全新 baseline 初始化，不执行 V1 数据迁移。
2. Store schema 只允许前向升级；每个升级有唯一 migration id、来源版本、目标版本、checksum、预检和回滚说明。
3. 升级脚本必须在 staging/verified backup 上执行；不在运行中的四库上静默 `ALTER`。
4. 任何破坏性变化（删除列/改变身份/修改 FIT-AP 实体）必须生成新 schema family 或经 ROG 明确签收，不能伪装成兼容小升级。
5. 旧版本不能读取未知新 schema；应返回明确的 `SCHEMA_VERSION_UNSUPPORTED`。
6. 禁止自动 downgrade。需要回退时恢复经验证的完整备份和对应程序 Build ID。

## 3. FIT-AP 专项版本要求

采用独立 `fit_aps` 后，必须：

- 提升 Static schema family 或发布新的 V2 baseline；
- 同步更新 Dynamic/Facts/Tasks/History 对 `fit_ap_id` 的引用版本；
- 禁止在同一 schema family 中一部分表使用 `devices.kind='fit_ap'`、另一部分使用 `fit_aps`，形成双重身份；
- 明确不迁移旧数据时，旧 schema 仅作为历史/离线工具输入，不是新库运行依赖。

## 4. 发布前门禁

每次版本发布前：

1. 检查四库 schema fingerprint；
2. `quick_check` + `foreign_key_check`；
3. 跨库 identity/recept 对账；
4. 恢复演练；
5. Product cold start；
6. Electron/Windows 运行验证（若涉及安装包）；
7. 记录未执行项为 `NOT VERIFIED`。

## 5. SQLite 兼容策略

- `STRICT` 为 V2 正式 Schema 要求，SQLite `<3.37` 不支持。
- 工具必须显示版本并拒绝低版本写入；低版本最多只允许不修改的文件信息查看，且不能当作完整 Schema 验收。
- 不因 Navicat 3.35.5 修改生产 Schema；使用 >=3.37 的 SQLite CLI/库或正式产品工具。

