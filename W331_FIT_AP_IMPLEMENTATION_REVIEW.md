# W331｜FIT-AP 正式分表实施审查

## 当前状态

**WAIT_ROG_IMPLEMENTATION**

审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`（当前远端 `nc-v2`）。

相对 W330 基线的生产代码差异：无。`git diff --name-status 9d2b351..origin/nc-v2` 为空，因此本轮不重复 W329/W330 的 FIT-AP 模型审计，也不把既有设计文档当成实施证据。

## 待审查增量清单

收到 ROG 新生产提交后，仅检查该提交及其必要父链：

| 检查项 | 必须核实的证据 |
| --- | --- |
| 普通设备实体 | `devices` 不再接受 `kind='fit_ap'`，AC 仍是普通设备。 |
| 独立实体 | `fit_ap_devices` DDL、独立整数主键、AC 外键和唯一约束。 |
| 无线子资源 | Radio/WLAN 的从属表、FK、删除/退役行为。 |
| Repository | 普通设备 Repository 与 FIT-AP Repository 的写入边界。 |
| CRUD/批量操作 | 普通设备创建、编辑、删除、退役、导入均拒绝 FIT-AP。 |
| AC 入口 | AC wireless discovery/refresh 是 FIT-AP 唯一写入口，且重复盘点幂等。 |
| API/Renderer | 列表、详情、光衰、Radio/WLAN、历史路径与 DTO 同步。 |
| 初始化 | fresh V2 初始化/重建入口创建新表且不迁移 V1 数据。 |

## 判定规则

- `NOT_STARTED`：没有生产增量。
- `IN_PROGRESS`：存在部分生产实现，但消费者或初始化不完整。
- `PUSHED`：改动只在 ROG 分支/远端分支，未进入 `nc-v2`。
- `INTEGRATED`：代码与测试已进入 `nc-v2`，但未完成 Product/Windows 证据。
- `VERIFIED`：有代码、定向测试和必要 Product/Windows 证据。

当前判定：FIT-AP 分表为 `NOT_STARTED`；不能标记 `INTEGRATED` 或 `VERIFIED`。

## 复核交付要求

每个缺陷必须记录：生产提交 SHA、文件/函数、实际 SQL 或调用链、影响、最小修复建议、测试名称和验收标准。未收到新生产提交前，不创建生产修复，也不重复 W330 报告。
