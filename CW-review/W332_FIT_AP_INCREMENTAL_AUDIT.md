# W332｜FIT-AP 独立分表增量审查

## 基线与范围

本报告绑定当前 `nc-v2`：`d6042340c5e1164765ee2ff3b2db423ce50831e4`。比较范围为 W331 参考基线 `9d2b3510358de1e63dd688dca97a763170a42bbb` 到当前主线，重点核对 FIT-AP 分表相关增量及未集成候选。

## 当前主线实际模型

状态：**FAIL（固定分表要求未进入主线）**。

| 层 | 当前证据 | 结论 |
|---|---|---|
| Static DDL | `src/netconsole/repositories/v2_integer_foundation.py:1375-1381`：`devices.kind` 允许 `fit_ap`；`1394-1398`：`fit_ap_ac.fit_ap_id REFERENCES devices(device_id)` | FIT-AP 仍是普通设备表的一种 kind。 |
| 身份/创建 | `v2_integer_foundation.py:2527-2533`、`2571-2574`：`register_device`/`save_device` 接受 `kind='fit_ap'` | 普通设备写接口仍可创建/编辑 FIT-AP。 |
| 归属 | `v2_integer_foundation.py:2739-2756`：`enroll_fit_ap` 写 `fit_ap_ac`，并通过 `devices` 检查两端 kind | AC/AP 归属存在，但没有独立 AP 实体表。 |
| Catalog | `src/netconsole/repositories/v2_integer_catalog.py:261-293,500-576`：按 `devices` 和 `fit_ap_ac` 查询 | Product 读链路仍消费 mixed model。 |
| Product/API | `src/netconsole/backend/v2_persistent_catalog.py:221-301,548` 仍允许 `fit_ap` kind；批量入口 `src/netconsole/backend/api/device_batch_import_export_router.py:19` 仍在枚举中 | 普通设备入口尚未全面排除 FIT-AP。 |
| Radio/WLAN | 当前主线未发现 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans` 或同等独立表实现 | 未形成独立子资源实体链。 |

在当前主线 `src`/`tests` 中搜索 `fit_ap_devices|fit_ap_radios|fit_ap_wlans|FIT_AP_SPLIT_SITE_VERSION` 没有结果。不能以旧候选分支中的文件证明主线完成。

## 未集成候选状态

| 候选 | 远端 SHA | 主线关系 | 代码内容 | 判断 |
|---|---|---|---|---|
| A193 | `32a14df1506aa84a887246e31cadccdcb0fdf4c4` | tip 非祖先，`git cherry` 8 个 `+` | split Static fixture/base 候选 | **PUSHED / NOT INTEGRATED** |
| A194 / PR #163 | `a9014cdfd341962e5c75638e6e6d6d9553a14248` | tip 非祖先，`git cherry` 9 个 `+` | split first-run、ordinary boundary 测试；PR #163 OPEN/DRAFT，9 commits、9 files、951 additions | **PUSHED / NOT INTEGRATED** |
| A203 | `f448e5a3430dc89ae1bc9990b773f7bb95590212` | tip 非祖先，`git cherry` 2 个 `+` | split ordinary read、FIT-AP catalog API/repository 候选及 Product split 测试 | **PUSHED / NOT INTEGRATED** |
| D198 | `d677718293237cc68d35cf1113d392e96eda9d58` | tip 非祖先，`git cherry` 2 个 `+` | Renderer `v2FitApCatalog` 与 `AcFitApCatalog` 消费者及测试 | **PUSHED / NOT INTEGRATED** |

用户提供的截图 SHA `7448e5a3` 在当前可访问 Git 对象和远端引用中无法解析，不能作为代码或合入证据。

## 影响矩阵

| 消费者 | 当前主线 | 分表后必须改变的边界 |
|---|---|---|
| 普通设备列表/搜索/导入 | 允许 `fit_ap` kind | 只能查询 `devices`；FIT-AP API 必须从普通 CRUD 排除。 |
| AC/AP 目录 | `fit_ap_ac JOIN devices` | 改为 `fit_ap_devices`，并校验 AC 是 `devices.kind='ac'`。 |
| 光衰/轨旁 AP | 多处以 `ap.device_id`、`devices.kind='fit_ap'` 读取 | 明确 AP 主键、AC 执行主体和 AP 观测目标的类型化引用。 |
| Tasks/History/Raw/Facts | 许多字段叫 `device_id` 或 `fit_ap_id`，约束依赖当前 mixed model | 需要产品契约决定实体类型和跨库校验，不能只替换 SQL 表名。 |
| 初始化 | `v2_integer_foundation.py:3073-3145` 以 `_STORES` 建库 | 必须新增独立表、索引、AC/AP 初始化和冷读校验。 |

## 集成前置条件

1. 在最新 `nc-v2` 上 rebase 候选，不直接合入旧草稿。
2. 在普通设备创建、编辑、导入、批量退役路径加入拒绝 FIT-AP 的负向测试。
3. 在 AC 无线入口加入真实 split API、AP 详情、Radio/WLAN 和历史/R​aw 关联测试。
4. 在四库冷读和 Product 启动测试中证明同数字不同实体不会串线。
5. 在上述条件完成前，W332 不能标记 INTEGRATED 或 VERIFIED。
