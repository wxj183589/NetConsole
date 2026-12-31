# W317｜V2 数据库重建 Runbook（设计稿）

## 0. 运行边界

本 Runbook 只允许在隔离开发环境执行，目标是 `D:\NetConsoleData-dev-v2`。审计起始 SHA 为 `9d2b3510358de1e63dd688dca97a763170a42bbb`，完成前远端回读为 `4e326890e7ac56a7f28178f9f6d227afa01e189b`；本次审计没有执行下列命令，也没有触碰 `D:\NetConsoleData`、`D:\NetConsoleData-dev` 或任何用户数据。

执行人必须先确认：

- 当前 Git SHA 与构建 Build ID 一致；
- Windows SQLite runtime >= 3.37.0；
- 目标路径不是生产根、V1 根或当前应用正在使用的根；
- 已有根的备份/保全责任人已确认；
- PowerShell 以显式参数传入数据根，不能依靠隐含环境变量。

## 1. 预检（只读）

```powershell
$DataRoot = 'D:\NetConsoleData-dev-v2'
$env:NETCONSOLE_DATA_ROOT = $DataRoot

# 由产品提供的诊断命令；若当前构建尚未提供，必须记录 BLOCKED，不能自行替代
python -m netconsole.diagnostics.storage --root $DataRoot --mode preflight
```

预期：`NOT_EXISTS` 或受控空 staging；报告 Git SHA、SQLite 版本、root lock、路径归属和 schema plan。任何 `PRODUCTION_ROOT`、`V1_ROOT`、`NON_EMPTY_UNOWNED` 或版本不足均失败。

## 2. 初始化

```powershell
python -m netconsole.storage.initialize-v2 `
  --root $DataRoot `
  --schema-family v2-native `
  --no-v1-import `
  --expected-git-head <CURRENT_SHA>
```

命令名以最终 ROG 实现为准；本行是执行契约，不代表当前主线已经提供该 CLI。命令必须：

1. 先写 staging；
2. 按 Static → Dynamic → Tasks → History/Raw 顺序初始化；
3. 每库完成 quick/FK 检查；
4. 最后发布 manifest；
5. 输出 operation id、文件列表、schema versions、hash 和 `READY`/`FAILED`。

## 3. 首次业务 smoke

1. 以 Product 正式入口创建一个局点 profile。
2. 以 AC 管理入口登记一个 AC。
3. 如测试需要，登记一个独立 FIT-AP，确认普通设备列表不包含它。
4. 检查四库仍无采集任务时的空状态。
5. 不启动真实采集，不填入假 Raw/History。
6. 关闭应用后重新打开，确认 manifest、四库和身份可读。

## 4. 失败注入和回滚

在隔离 staging 中分别模拟：

- Static 建表失败；
- Dynamic schema fingerprint 不匹配；
- Tasks 初始化中断；
- Raw 目录创建失败；
- manifest 原子发布失败；
- 重复初始化并发。

每项预期：目标根不被发布为 READY，已存在内容不被覆盖；残留 staging 可按 operation id 清理，保留失败报告。不得用 `rm -rf`/递归删除未知根，也不得删除正式数据库或 Raw。

## 5. 升级/重建安全

- 新库首次初始化和后续 schema upgrade 分开；不能把“重建”伪装成 upgrade。
- 升级前生成四库/Raw manifest 和校验值，停止写入 owner，确认 WAL/锁安全。
- 失败时恢复到同一 verified snapshot；禁止从 V1 DB 自动导入。
- 只允许向前迁移，禁止自动降级；不兼容时阻断启动并输出恢复步骤。

## 6. 验收证据清单

每次执行必须保存：

- `preflight.json`；
- `initialize-result.json`；
- manifest 与每个文件的 SHA-256/size；
- SQLite runtime version；
- `quick_check`/`foreign_key_check` 输出；
- Product smoke 请求和响应的脱敏摘要；
- 失败注入/回滚日志；
- 执行 Git SHA、Build ID、Windows 主机和时间。

未有 Windows 实机执行前，状态只能是 `NOT VERIFIED`，不能以 Linux 或源码检查替代。

