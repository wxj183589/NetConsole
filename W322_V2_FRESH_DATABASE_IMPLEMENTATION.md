# W322｜V2 全新数据库初始化实施准备

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。目标目录：`D:\NetConsoleData-dev-v2`。

**本文件是实施设计，未执行初始化、重建或任何数据库写入。** 不读取、不迁移、不覆盖 V1 数据。

## 1. 设计前提

- V2 dev-v2 是新数据根，不迁移 V1 数据库。
- Static、Dynamic、Tasks、History 使用独立文件/职责；Raw 是不可变证据目录。
- FIT-AP 使用独立 `fit_aps.fit_ap_id`，不使用 `devices.kind='fit_ap'`。
- IP 是 AC 盘点得到的观测属性，不设计 DHCP lease 作为身份机制。
- SQLite 必须满足当前 Schema 的 SQLite 版本要求；STRICT 表至少需要 SQLite 3.37.0。
- 初始化工具必须在真正执行前验证 `sqlite3 --version`、目录锁和 manifest。

## 2. 建议目录布局

```text
D:\NetConsoleData-dev-v2\
  manifest.json
  locks\init.lock
  config\product.json
  sites\<site-id>\
    static.sqlite3
    dynamic.sqlite3
    tasks.sqlite3
    history.sqlite3
    raw\
      receipts\
      payloads\
  runtime\
  staging\
  backups\
  diagnostics\
```

实际产品目录命名由 ROG/运行时契约确认；本布局不是已实现路径契约。

## 3. 初始化阶段

### Phase 0：Preflight（只读）

1. 确认目标是 `D:\NetConsoleData-dev-v2`，拒绝 V1 根和非空生产根。
2. 确认进程/用户权限、磁盘空间、SQLite >= 3.37.0。
3. 若目录已存在，读取 manifest；没有显式 `--new`/人工确认不得覆盖。
4. 创建运行锁，防止双初始化。

### Phase 1：Static

按依赖顺序创建 organizations/site profile、普通 `devices`/`ac_devices`、独立 `fit_aps`、`fit_ap_radios`、`fit_ap_wlans`、assignment/replacement 和必要的点位元数据。创建后执行 FK/唯一约束检查。

初始数据只能来自显式产品配置或空库。若预置 AP，必须同时提供已核验 AC 和 AP 证据；不根据 IP/名称自动生成 AP。

### Phase 2：Dynamic

创建 current/facts/observation 结构，初始为空。不得用 V1 旧快照填充 Current；每个后续 Current 需要 task/session/generation/evidence。

### Phase 3：Tasks

创建任务、session、generation、parent/child、cancel/stop/drain/recovery、owner claim 所需结构，状态初始为无运行任务。初始化不得派发采集。

### Phase 4：History

创建不可变事实、事件、receipt locator、AP assignment/replacement history 结构。History 初始为空且可通过 schema/version 读取。

### Phase 5：Raw and manifest

创建 Raw 子目录和只读/权限检查；写 manifest（schema family、每库版本、创建时间、product build id、根路径、hash）。manifest 通过原子临时文件 rename 发布。

## 4. 成功条件

- 四库 schema 版本正确且全部 quick_check 通过；
- `foreign_key_check` 通过；
- 普通设备和 FIT-AP 表实体域独立；
- 跨库 identity validator 通过空库检查；
- Raw 目录可写但历史 payload 策略明确；
- manifest 完整、hash 可重算；
- 无遗留临时文件、锁或半成品数据库；
- 产品首次启动只读取新根，不连接 V1。

## 5. 失败与回滚

任何阶段失败：停止后续阶段，保留诊断日志和失败 manifest，关闭连接，删除本次初始化专属的 staging 文件；不得删除用户已有目录。是否自动删除本次新建数据库必须由显式安全策略决定，默认移动到 `backups/failed-init-<timestamp>`，不直接递归删除。

## 6. 当前实施状态

当前主线尚未证明存在按上述独立 FIT-AP schema 执行的初始化入口，状态为 `BLOCKED/NOT VERIFIED`。这份设计不能被当作已实施的数据库契约；ROG 需先确认公共 Schema、路径和启动契约。
