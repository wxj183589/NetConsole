# W317｜V2 全新数据库初始化规范

## 1. 适用范围和状态

- 目标数据根：`D:\NetConsoleData-dev-v2`。
- 起始基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；结束回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。增量提交未改变初始化所依赖的四库核心 DDL。
- 本文件是设计规范；本轮**未创建、删除、重建或打开**目标数据根。
- 不迁移 V1 数据库，不把 V1 服务、Repository、UUID 或 Raw 目录作为初始化输入。
- 状态：`PARTIAL`。现有 V2 有四库初始化和 manifest/完整性检查骨架；W314 要求的独立 FIT-AP 实体还未在主线 Schema 落地。

## 2. 前置条件

1. 使用 V2 正式构建和当前 Git SHA 生成初始化 manifest。
2. SQLite 运行库版本 `>= 3.37.0`，因为当前/目标 Schema 使用 `STRICT` 表。
3. Navicat Premium 16.3.7 内置 SQLite 3.35.5 不满足条件；不得为了 Navicat 兼容而移除 STRICT。
4. 运行时必须显式设置数据根；不能使用仓库、安装目录、LocalAppData、系统 Temp 或现有生产根。
5. 根目录必须不存在，或被明确标识为本次空初始化 staging；非空目录拒绝复用。

## 3. 目录布局

```text
D:\NetConsoleData-dev-v2\
├─ config\storage-manifest.json
├─ sites\<site_id>\
│  ├─ static.sqlite3
│  ├─ dynamic.sqlite3
│  ├─ tasks.sqlite3
│  ├─ history.sqlite3
│  └─ raw\
├─ runtime\
├─ backups\
└─ staging\
```

每个局点有独立四库和 Raw 根；`site_id` 只在新 V2 根内定义，不从 V1 推导。

## 4. 初始化顺序

### Phase 0：锁和 manifest staging

1. 获取 root lock，检查没有其他初始化/运行 owner。
2. 创建 staging 目录和 operation id。
3. 生成未发布的 manifest，记录 `installation_id`、目标根、Git SHA、SQLite 版本、schema versions 和 operation id。

### Phase 1：Static

1. 建立组织、site profile、普通 `managed_devices`/AC 和独立 `fit_aps` Schema（待 ROG 批准最终名称）。
2. 建立 Radio/WLAN 关系表、位置关系和软退役字段。
3. 建立正整数 ID 分配规则、唯一约束和索引。
4. 插入最小 site profile；不导入 V1 设备或 UUID。

### Phase 2：Dynamic

1. 创建 Current/Facts 表和 evidence hash 字段。
2. 初始化为空，不伪造在线状态、地址或光衰。
3. 开启 `PRAGMA foreign_keys=ON`（文件内 FK）并验证 schema fingerprint。

### Phase 3：Tasks

1. 建立 task/session/generation、parent-child、receipt、stop/drain/recovery 表。
2. 初始化无运行任务、无 claims、无待处理 writer。
3. 检查重复派发约束和任务 ID 正整数约束。

### Phase 4：History 和 Raw

1. 创建 History facts/index 表和 Raw receipt locator 表。
2. 创建 `raw/receipts`、`raw/runs`、临时 staging 子目录。
3. 初始化为空；不能用静态初始化记录伪造历史采集。

### Phase 5：校验和发布

1. 各库执行 `PRAGMA quick_check` 和 `PRAGMA foreign_key_check`。
2. 对照 manifest 中的文件大小、SHA-256、schema version 和 site identity。
3. 执行跨库 identity smoke：空状态允许，任何孤儿 identity 必须失败。
4. 原子发布 `storage-manifest.json`；在此之前程序不得把局点标为 READY。

## 5. 初始化后最小业务数据

允许的最小样本：一个站点、一个 AC、零或明确登记的 FIT-AP。若创建 AP：

- `fit_ap_id` 必须来自独立 AP 序列；
- `ac_id` 必须存在且是 AC；
- 不写 DHCP 租约、地址周期或伪造光衰；
- 物理位置只有在用户/Golden fixture 明确提供时写入；
- 不用普通设备 API 代建 AP。

## 6. 失败和重复保护

- 任一库创建或校验失败：标记 operation failed，删除本次 staging，已有根不变。
- manifest 发布失败：局点保持不可用，不自动“修复”为 READY。
- 重复初始化：已有非空根/相同 operation lock 时拒绝。
- 启动后发现版本不兼容：只读诊断或迁移计划，不静默降级/降版本。

