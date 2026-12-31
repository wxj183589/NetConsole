# W314｜无 V1 迁移的新库重建影响

## 1. 适用范围

用户已确定：V2 不迁移 V1 历史数据库，直接在 `D:\NetConsoleData-dev-v2` 按新设计初始化。本文只评估影响，不执行重建，不连接现有生产/开发数据根。

起始审计基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；完成前远端回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量提交未改变新库初始化所依赖的核心 DDL。

## 2. 可复用与不可复用

### 可复用

- V2 正整数身份、局点隔离、四库文件布局和 Raw 目录规则。
- `PersistentIntegerSite`、catalog writer 的新局点初始化/完整性检查骨架。
- Product API 的 scope/launch 校验和 Raw-first 证据原则。
- FIT-AP 的 AC 资源、光衰、History 读取契约中已经明确的字段语义，但需要改绑到新 `fit_aps` 实体。

### 不可复用为新身份来源

- V1 `devices.uuid`、旧 Repository、旧 Service、旧数据库表。
- 当前混合 `devices.kind='fit_ap'` 结构，若最终批准独立实体模型，不能作为新库目标结构。
- V1 历史地址、名称或旧 UUID 推导新 AP ID。
- 旧运行时、旧 Launcher、旧 Web API。

历史数据仍然可以作为离线参考或 Golden 输入，但不能成为 V2 Product 运行时依赖。

## 3. 新根初始化影响

新根应拥有独立：

- `installation_id`；
- root `storage-manifest.json`；
- site registry；
- Static/Dynamic/Tasks/History schema version；
- Raw root 和 receipt namespace；
- 备份/恢复 owner；
- 与现有 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 不同的数据根锁。

不复制旧库，不复用旧 `site_id` 作为“迁移成功”证明；若测试要使用固定业务编号，应由新库初始化显式创建并记录来源。

## 4. 业务初始化顺序

1. 创建根目录、目录锁和 manifest staging 文件。
2. 创建 `sites/<site_id>/static.sqlite3`，建立普通设备/AC/FIT-AP 独立 Schema。
3. 写入最小 site profile、组织、AC 和明确的 FIT-AP（若场景需要）。
4. 创建 Dynamic、Tasks、History，并设置同一 schema family 的兼容版本。
5. 创建 `raw/` 子目录、receipt 目录和权限。
6. 执行 `quick_check`、`foreign_key_check`、跨库身份样本检查。
7. 仅在所有检查通过后发布 manifest。

失败时删除本次 staging，保留已有根；不得覆盖同名非空目录，不得将半成品注册为可用局点。

## 5. 产品和测试影响

- 设备列表的普通设备计数不能再包含 FIT-AP。
- AC 页面必须以 AC ID 查询从属 `fit_aps`。
- AP 光衰/无线页面需要使用 `fit_ap_id`，不能假设是 `device_id`。
- 现有测试若构造 `{kind: 'fit_ap'}` 的普通设备 fixture，需要迁移为独立 AP fixture；这属于后续测试/公共 Schema 任务，不在本轮修改。
- 已有旧库兼容测试只能保留为历史/离线验证，不能作为新库 Product 通过证据。

## 6. 数据损失和验收边界

不迁移意味着：

- V1 设备、任务、历史和 Raw 不会自动出现在新 V2 局点；这是明确产品决策，不是重建失败。
- 任何需要历史对照的验收必须使用只读 Golden 副本/脱敏样本，并明确 `GOLDEN` 证据级别。
- `D:\NetConsoleData-dev-v2` 的首次初始化验收不能写入真实用户数据。
- 备份恢复应验证新库身份连续性，而不是与 V1 UUID 相等。

## 7. 阻塞与下一步

阻塞项：

1. ROG 尚未在主线落地独立 `fit_aps` Schema；当前文档不能被当作已实现。
2. 需要确定 Radio/WLAN 是 Static 定义还是另有 Dynamic 资源表。
3. 需要更新普通设备 Product API 的输入校验，确保它无法操作新 AP 表。
4. 需要用新库 fixture 重跑 AC/FIT-AP Product 测试。

