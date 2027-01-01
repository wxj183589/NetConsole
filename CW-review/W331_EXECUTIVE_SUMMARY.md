# W331｜未集成成果与 P0 增量核证摘要

## 结论

审计基线是远端 `nc-v2` 的实际 HEAD：

`9d2b3510358de1e63dd688dca97a763170a42bbb`

用户提供的 `bd42d6764a21394fa7e22b402b2a4fab4e62b523` 存在于远端验证分支 `verification/nc-lowio-a203-bd42d676` 的历史中，但不是当前远端 `nc-v2` HEAD。本轮不能把验证分支或截图 SHA 当作主线集成证据。

`git log 9d2b3510..origin/nc-v2` 为空，因此相对 W330 的生产主线没有新增代码变化。W330 关于 FIT-AP 混合实体、四库类型引用和 Catalog/Ground 双控制面的结论继续有效。

## 逐项状态

| 成果 | 远端分支 / 完整 SHA | 当前状态 | 集成判断 |
| --- | --- | --- | --- |
| D198 | `codex-D/D198-fit-ap-catalog-consumer` / `d677718293237cc68d35cf1113d392e96eda9d58` | PUSHED | 未进入 `nc-v2`；Renderer 是预接入消费者，依赖 split API |
| A203 | `codex-A/A203-split-ordinary-read` / `f448e5a3430dc89ae1bc9990b773f7bb95590212` | PUSHED | 未进入 `nc-v2`；提供 split 只读 API/普通设备隔离候选 |
| A193 | `codex-A/A193-fit-ap-static-base` / `32a14df1506aa84a887246e31cadccdcb0fdf4c4` | PUSHED | 未进入 `nc-v2`；PR #163 的基础提交之一 |
| A194 | `codex-A/A194-fit-ap-device-boundary` / `a9014cdfd341962e5c75638e6e6d6d9553a14248` | PUSHED | 未进入 `nc-v2`；PR #163 HEAD |
| PR #163 | `codex-A/A194-fit-ap-device-boundary` / `a9014cdfd341962e5c75638e6e6d6d9553a14248` | OPEN / DRAFT / MERGEABLE | Git 级无冲突，不等于生产可集成；无 checks |
| NC-LowIO 验证分支 | `verification/nc-lowio-a203-bd42d676` / `4abf8b08747c56a63972e0a96a72c5e9759f1823` | PUSHED | 未进入 `nc-v2`；仅为验证组合 |

相关 DSH 分支也未以原始 tip 进入主线：A188、A189、B214、C192、C193、D194、E211、F200。本报告区分了 patch-equivalent 与原始 SHA；A187 的 tip 未成为主线祖先，但 `git cherry origin/nc-v2 origin/codex-A/A187-three-source-staged-stop` 给出 `-`，表示其补丁等价内容已存在于当前主线，不能再按“未集成原始提交”重复开发。

## P0/P1 判断

### P0：FIT-AP 仍未进入正式分表生产链

当前主线仍有：

- `src/netconsole/repositories/v2_integer_foundation.py:1375-1398`：`devices.kind` 仍允许 `fit_ap`，`fit_ap_ac.fit_ap_id` 仍引用 `devices.device_id`。
- `src/netconsole/repositories/v2_integer_foundation.py:2527-2574`：普通设备创建/编辑仍可接受 `kind="fit_ap"`。
- `src/netconsole/backend/v2_persistent_catalog.py:213-245`：通用设备 Catalog 仍接受 `fit_ap` 过滤。
- `src/netconsole/backend/api/device_batch_import_export_router.py:15-20`：批量导入 DTO 仍允许 `fit_ap`。

PR #163 新增了 fresh-site 的 `fit_ap_devices`，但只通过显式 split schema 路径生成；大量生产消费者仍查询 `fit_ap_ac`、`devices.kind='fit_ap'`，split Product 入口明确只安装只读路径。因此它是实施候选，不是完整接管。

### P1：四库和生命周期仍不能宣称完整接管

- `Tasks/History` 的 split 候选增加了带 `entity_kind='FIT_AP'` 的 subject 表，但没有跨 SQLite 到 Static `fit_ap_devices` 的数据库级外键，也没有证明 Product 写入时完成应用级存在性/归属核验。
- 当前主线仍同时存在 Catalog `CollectionScheduler` 与 Electron Ground 的 `GroundTaskScheduler`、`DeepMrCollectionScheduler`；没有新主线证据证明它们被同一个生命周期注册表统一见证。
- Syslog 代码有 TCP/UDP start/stop/drain 分支，但本轮没有 Windows Product 资源释放证据。

## 可合入结论

当前没有可以不经同步、测试和产品边界复核就直接合入 `nc-v2` 的成果。

推荐顺序：先以最新主线重放/整理 PR #163 的 fresh split foundation，再补齐所有 `fit_ap_ac`/`devices.kind` 消费者；然后接入 A203 的普通设备只读边界和 typed FIT-AP API，最后接入 D198 Renderer。每一步都必须有普通设备负向测试、AC 无线正向测试、四库冷读和 Product 入口证据。

## 证据等级

本轮结论为 CODE/GitHub 静态证据。未执行 pytest、Electron、Windows、真实数据库重建或真实设备验收；因此不能写成 VERIFIED/INTEGRATED。

