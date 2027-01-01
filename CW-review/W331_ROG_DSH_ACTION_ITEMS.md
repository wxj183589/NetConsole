# W331｜ROG / DSH 可执行清单

## ROG 决策项

### ROG-331-01｜确认真实主线基线

- 当前远端 `nc-v2`：`9d2b3510358de1e63dd688dca97a763170a42bbb`。
- `bd42d676…` 只在验证分支历史中可见。
- 需要先决定是否把验证分支成果纳入正式集成计划；不能以 `bd42` 作为已经更新的主线。

### ROG-331-02｜批准 split foundation 的集成层级

PR #163 是 Draft，GitHub 无 checks。建议先 rebase 到实际 `nc-v2`，以 fresh-site isolated candidate 方式审查，不直接作为正式 Product 默认 schema。

合入前必须明确：split site 是正式默认 profile，还是暂时只读实验 profile。当前代码只支持后者的证据强度。

### ROG-331-03｜冻结分表消费者迁移顺序

推荐：

1. `devices`/`fit_ap_devices` DDL 与初始化。
2. 普通设备 CRUD、导入、归档、批量退役负向封闭。
3. AC wireless discovery 唯一写入 `fit_ap_devices`。
4. `fit_ap_ac`、`devices.kind='fit_ap'` 的 Repository/Service/Task/History 消费者全部迁移。
5. Radio/WLAN API/Repository/Current/History。
6. A203 split ordinary read。
7. D198 Renderer consumer。
8. Product/Electron/Windows cold-read and resource evidence。

### ROG-331-04｜冻结四库 typed reference

在分表 Product 中禁止裸整数猜测实体类型。每个 Tasks/History/Current/Facts 写入必须带 `entity_kind` 或明确分列，并在 Static snapshot 上做存在性、归属、代次和退役状态校验。

### ROG-331-05｜冻结 Catalog/Ground ownership

保留现有 Catalog `CollectionScheduler`，不要再建第三套调度器。为 Catalog、Ground、Syslog、有限采集、常驻监听分别列出唯一 owner、停止信号、drain witness、recovery claim 和资源释放证据。

## DSH 原负责人修改项

| 负责人/成果 | 必须补强 | 验收证据 |
| --- | --- | --- |
| A193/A194 / PR #163 | 将 split foundation 与完整业务消费者对齐；否则保持 isolated read-only profile | fresh init、ordinary negative、AC/AP positive、四库冷读、Product test |
| A203 | 在最新主线 rebase；补充普通设备写入口、导入、批量退役边界和 split API 的 Product 入口 | API/Product negative + positive tests |
| D198 | 等 backend typed API 正式进入候选后再接 Renderer；补充页面加载/空/失败/局点切换和实际 Electron 证据 | Renderer tests + Electron smoke |
| B214/C192/C193/D194/E211/F200 | 当前原始 tip 均未进主线；由原负责人确认是否 cherry-pick、patch-equivalent 或淘汰 | 原始 SHA、主线 SHA、复测结果、Windows/Golden evidence |

## 直接合入清单

当前为空。

“GitHub MERGEABLE/CLEAN”只说明 PR #163 的 Git 合并算法无冲突；它没有通过生产 schema、业务消费者、CI、Product 或 Windows 门禁。

## 本轮执行证据

- 未修改生产代码、Schema、数据库、V1 或其他 worktree。
- `pytest` 在本环境不可用；没有安装全局依赖、重建 venv 或伪造测试结果。
- 未执行 Electron、Windows、真实设备或数据库重建。
- 本清单中的测试要求是待执行验收，不是 PASS。

