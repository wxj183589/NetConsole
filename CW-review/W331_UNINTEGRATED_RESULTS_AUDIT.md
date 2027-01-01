# W331｜未集成成果逐项审查

## 基线核验

| 项目 | 结果 |
| --- | --- |
| 仓库 | `wxj183589/NetConsole` |
| 审计分支 | `cw/w331-unintegrated-p0-audit` |
| 实际远端 `nc-v2` HEAD | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 用户提供的 `bd42d676…` | 不在 `origin/nc-v2`；位于 `origin/verification/nc-lowio-a203-bd42d676` 的历史 |
| 主线增量 | `git log 9d2b3510..origin/nc-v2` 无输出 |
| 审计工作区 | 独立 worktree，未修改根工作区或其他 worktree |

## D198

- 分支：`origin/codex-D/D198-fit-ap-catalog-consumer`
- SHA：`d677718293237cc68d35cf1113d392e96eda9d58`
- `merge-base --is-ancestor`：否。
- 主要内容：`apps/desktop_renderer/src/api/v2FitApCatalog.ts`、`AcFitApCatalog.vue`、相关 Renderer 测试，以及 Catalog 退出/消费者契约调整。
- 关键证据：`v2FitApCatalog.ts` 明确写着 “Pre-activation consumer”，只调用 `/api/v2/integer/catalog/acs/{ac_id}/fit-aps`；D198 tip 自身没有 `src/netconsole/backend/v2_persistent_fit_ap_catalog.py` 或对应 Repository。
- 判断：`PUSHED / NOT INTEGRATED`。不能单独合入；需要 A203/C194 类型 API 先进入主线，并需要真实 split Product 入口证明。

## A203

- 分支：`origin/codex-A/A203-split-ordinary-read`
- SHA：`f448e5a3430dc89ae1bc9990b773f7bb95590212`
- `merge-base --is-ancestor`：否。
- 主要内容：`v2_persistent_fit_ap_catalog.py`、`v2_persistent_fit_ap_catalog` Repository、split Product child 只读路由和 `tests/test_v2_fit_ap_catalog_api.py`、`tests/test_v2_split_ordinary_device_boundary.py`。
- 正向证据：API 按 AC 读取 `fit_ap_devices`，校验 `entity_kind='FIT_AP'`、AC 归属、游标和站点/launch scope；普通设备列表/归档测试排除了同号 AP。
- 限制：API 只有读取；没有 FIT-AP 创建、更新、退役或 Radio/WLAN 业务入口。split child 仍只挂载普通设备读和可选 FIT-AP 读，未安装完整采集器。
- 判断：`PUSHED / NOT INTEGRATED`。可作为候选组件，但必须与 fresh schema、完整消费者迁移和 Product 测试一起评审。

## A193/A194 与 PR #163

- PR：`https://github.com/wxj183589/NetConsole/pull/163`
- base：`nc-v2`
- head：`a9014cdfd341962e5c75638e6e6d6d9553a14248`
- 状态：OPEN、DRAFT、MERGEABLE、CLEAN；GitHub 返回 “no checks reported”。
- A193 tip：`32a14df1506aa84a887246e31cadccdcb0fdf4c4`。
- A194/PR tip：`a9014cdfd341962e5c75638e6e6d6d9553a14248`。
- 变更范围：9 commits、9 个生产/测试文件组；核心是 `v2_fit_ap_static_schema.py`、`v2_integer_foundation.py`、fresh split first-run、split Product read-only child 和三组测试。

### 候选的有效部分

- `v2_fit_ap_static_schema.py:10-58` 创建独立 `fit_ap_devices`、`fit_ap_radios`、`fit_ap_wlans`，AC 使用 `(ac_id, ac_kind)` 约束。
- `v2_fit_ap_static_schema.py:21-47` 保护 active AC、FIT-AP identity 不变、禁止直接删除 FIT-AP，并阻止仍有 active AP 时直接退役 AC。
- `tests/test_v2_fit_ap_static_split.py:24-76` 覆盖同号 AC/AP、普通 `devices` 不含 AP、外键和退役触发器。
- `tests/test_v2_split_ordinary_device_boundary.py:57-97` 覆盖普通列表与归档导出不返回 AP。

### 不能直接合入的原因

1. split schema 只在显式 fresh-site split 路径启用，当前默认 `_STORES` 仍是混合 `devices.kind='fit_ap'` 模型。
2. `v2_persistent_catalog_child.py:_serve_split_catalog` 只安装普通设备读和可选 FIT-AP 读；`v2_integer_persistent_bootstrap.py:_verify_built_site` 对 split schema 明确跳过旧 collector capability checks，且 split Product session 不安装 collectors。
3. PR 之外的大量消费者仍查询 `fit_ap_ac` 和 `devices.kind='fit_ap'`，包括 `v2_integer_catalog.py`、`v2_frozen_static_scope.py`、`v2_persistent_fit_ap_discovery.py`、`v2_product_optical_batch.py`、`v2_machine_transfer.py`、`v2_static_snapshot_validation.py`。这些消费者尚未有 split 版本。
4. `fit_ap_radios`/`fit_ap_wlans` 只有 DDL，没有对应完整 Repository、API、Renderer、Current/History 消费者。
5. `tests/test_v2_fit_ap_split_product_start.py:20-22` 在非 Windows 跳过；本轮没有 Windows 执行日志，且 PR 没有 GitHub checks。

判断：`PUSHED / GIT-MERGEABLE / NOT PRODUCTION-READY`。

## 其他已推送相关 DSH

以下是本次远端抓取到的相关分支。除 A187 的 patch-equivalent 标记外，均不能视为已进入 `nc-v2`：

| 分支 | tip SHA | `nc-v2` 状态 |
| --- | --- | --- |
| A187 | `f11707f2832412bf2d483333f40ddc6e1230e976` | 原 tip 非祖先；`git cherry` 为 `-`，补丁等价内容已在主线 |
| A188 | `bbc7a2c52a02ad82f601caad2d8f61f2f7966803` | 未进入 |
| A189 | `9b04da4fc7387f9f779e31264c77d497c4af7ca8` | 未进入 |
| B214 | `f720ceecaf765eff3f861914e85b0264c59ff75d` | 未进入 |
| C192 | `3e1eff44b1f52a6219446c597245ca0c84c1715e` | 未进入 |
| C193 | `e22fa7468efa43c06b2576f8afa6a51c0a3d4fa1` | 未进入 |
| D194 | `d886c07a63b40c1e05f5e894b156f50684dc7cd1` | 未进入 |
| E211 | `5e607bab1ce0ac363b1fbea2f0d31bf57372bd49` | 未进入 |
| F200 | `dbeea5b75285b12b3a34fc032a9ae000d64dfe07` | 未进入 |

`7448e5a3` 在当前抓取对象和远端引用中无法解析为 Git commit，不能作为 A203 代码或合入证据。

