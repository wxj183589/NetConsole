# NetConsole 第三阶段最终验收记录

更新时间：2026-12-11
产品代码基线：`cca8241fb5e606a0bc06f1ddf7608cf626c9b341`
验收文档基线：`3bb1eee562316a469592f7a769472c9c45259bfa`
DevStatus 基线：`564ffe56`
GitHub base：`github/main@679c6094717cba6482c4871dcf8d54bce30134b1`

## 六个 PR 统一结论

| PR | 当前 head | 远端状态 | 本轮结论 | 未关闭项 |
| --- | --- | --- | --- | --- |
| #138 CI | `3bb1eee5` | closed / merged；run `48593821703` success | PASS | CI 门禁通过并已进入主线；Review 记录仍需归档核对 |
| #139 HZL10 AP 归属 | `aa61efae` | open / Draft / mergeable=false | PARTIAL | 805 条开发关系已审计；67 条均为 `AC_FIT_AP_INFO_MISSING`，权威 AC/Identity 资料和 Electron 读回待补 |
| #140 Task DB | `4e3af5ca` | open / Draft / mergeable=false | PARTIAL | `db.zip` 缺失；读量、锁竞争、Electron Task Center 未验证 |
| #141 Comware V5/V9 | `ef1b761d` | open / Draft / mergeable=false | PARTIAL | 离线解析/回放通过；真实 V5/V9 只读设备未接入 |
| #142 Installer/DataRoot | `2d7f8e38` | open / Draft / mergeable=false | BLOCKED | 独立 Windows VM、系统盘/数据盘和非真实 DataRoot 缺失 |
| #143 AP/Excel/WPS | `28f6c16b` | closed / merged | PARTIAL | 308 passed、1 skipped；原始 190-AP 工作簿和真实 Electron/Excel/WPS GUI 未验证，已随主线进入代码 |

GitHub 复核结果：#138、#143 已合并；#139–#142 仍为 Draft 且 `mergeable=false`。本次主线推送未使用强推；#139–#142 不应在外部验收前直接合并。

## #138 CI 收口

远端 run `48477839043` 的非 Python job 已通过；Python Regression 在 55 分钟 job 超时后被取消，Engineering Hardening 因 `PYTHON_RESULT=cancelled` 失败。日志没有显示 Python assertion failure，根因是完整回归未在 job timeout 内完成。本轮将 timeout 调整为 75 分钟，并把测试根短 token 化以避免 Windows nested Git fixture 超过 MAX_PATH；新 run `48593821703` 的 Python Regression 与 blocking gate 均成功。

本地补充回放发现并修复了真实缺陷：

1. `upsert_device_optical_current_and_history` 在 `preserve_current=True` 时提前返回，丢失显式追加的光衰历史；现在保留 Current 同时写入 History。
2. Demo 历史首条样本时间早于当前快照，被正确判定为 stale；样本时间调整到当前快照之后。
3. 终态 payload 现有 `status` 字段漏在严格断言中，补齐断言。
4. 四个旧测试夹具仍向已退役的 `devices.station/station_id` 写入，改为使用当前 `rail_device_engineering` 权威表；未恢复已退役列。
5. 崩溃恢复测试故意留下硬链接发布文件；测试清理器现在保留并记录非独占文件，不再因安全保留策略使 pytest 收尾失败。
6. baseline-aware Python wrapper 的隔离目录改用短 token，并为子进程设置短任务标识，修复本机 Windows Git fixture 路径过长。

定向证据：上述受影响测试 `6 passed`，`tests/test_device_fact_repository.py` `32 passed`，测试清理/原始证据流 `22 passed`，Workspace layout `14 passed`；canonical Python Regression `6348 passed, 4 skipped, 2 deselected, 39 warnings`，Renderer `257 files / 1863 tests passed`，无生产数据写入。远端新 Actions run `48593821703` 完成且成功。

## HZL10 805/67 审计

- 当前关系：805 条；来源为开发 Authority 的 `ap_physical` current 关系。
- 身份：唯一关系 ID、精确 MAC 来源；重复交换机端口 0、重复站点+端口 0、多 AC Identity 0、最大 AC 资源数 1。
- 历史/审计：current 805、history 805、audit 805；重复执行新增 history 0。
- 未匹配：67 行、67 个唯一 lldp_id，全部 `AC_FIT_AP_INFO_MISSING`；未发现身份不一致、多解、多物理候选或端口冲突分类。
- 清单：`D:\study\NetConsole-Workspace\reports\maintenance\task-hzl10-organization-20261209\unmatched-lldp-20261210.csv`。
- 当前没有真实人工 `ap_physical` 冲突样本，人工保护仅由隔离测试覆盖；不将开发库结果应用到生产。

## 现场/外部验收状态

真实 Electron GUI、Excel/WPS GUI、Windows 安装生命周期、Comware V5/V9 现场设备、AP 工程权威资料、67 条未匹配原始 AC/Identity 证据和 PR Review 仍未由当前环境独立完成；远端新 CI run `48593821703` 已成功。详细的提供者、动作和标准见 `EXTERNAL_ACCEPTANCE_RESOURCE_CHECKLIST.md`。

## 安全旗标

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
HKLM_MODIFIED=0
INSTALLER_EXECUTED_OUTSIDE_VM=0
UNAUTHORIZED_DEVICE_WRITES=0
```

因此本阶段整体状态为 `PARTIAL`：#138、#143 已进入主线，但 #139–#142 及现场验收仍未完成。
