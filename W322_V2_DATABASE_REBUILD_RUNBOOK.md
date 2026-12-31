# W322｜V2 数据库重建 Runbook（设计稿）

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

**未执行。** 任何 PowerShell 命令都必须由 ROG 在隔离 dev-v2 环境审核后执行；本 Runbook 不授权连接 V1 或覆盖现有数据。

## 1. 人工确认点

在执行前逐项签字/记录：

- [ ] 当前分支和 Product Build ID 已记录；
- [ ] 目标绝对路径确为 `D:\NetConsoleData-dev-v2`；
- [ ] 目标目录不属于 V1、不含需要保留的用户数据；
- [ ] 已完成独立备份/快照；
- [ ] SQLite CLI 和 Python/Node 运行时版本符合要求；
- [ ] 生产进程、Electron 和测试进程均已关闭；
- [ ] ROG 已确认新的 Static schema、四库事务和初始化 CLI 契约。

## 2. 安全执行骨架

以下是命令形状，不是当前仓库已验证的 CLI 名称：

```powershell
# 只读预检；实际命令需替换为产品提供的正式入口
$DataRoot = 'D:\NetConsoleData-dev-v2'
Test-Path -LiteralPath $DataRoot
sqlite3 --version

# 预检通过后由正式 V2 Product 初始化命令执行，禁止自行拼装 schema
<V2-INIT-COMMAND> --data-root $DataRoot --fresh --no-v1-migration

# 由正式诊断/验收命令执行
<V2-HEALTH-CHECK> --data-root $DataRoot --all-stores --raw
```

当前源码审计未确认 `<V2-INIT-COMMAND>` 和 `<V2-HEALTH-CHECK>` 的正式名称，故这两项是 `NOT VERIFIED`，不能直接复制执行。

## 3. 执行顺序

1. preflight 与 lock；
2. Static schema + empty integrity check；
3. Dynamic schema；
4. Tasks schema；
5. History schema；
6. Raw directories/permissions；
7. manifest 原子发布；
8. 冷启动 Product，确认只打开 dev-v2；
9. 创建一个普通 AC 和一个独立 AP fixture（若产品支持显式 fixture）；
10. 运行 schema/product smoke，停止并保存证据。

初始化阶段不得启动真实采集、连接现场设备或读 V1 数据。

## 4. 故障演练

在复制的隔离目录内分别注入：Static 创建失败、Dynamic 创建失败、Raw 目录不可写、manifest rename 失败、重复初始化、进程强退。每次应：

- 返回非成功状态；
- 不发布半成品 manifest；
- 不留下可被 Product 当作健康库的半成品；
- 保存 diagnostics；
- 可从备份/失败 staging 恢复；
- 不影响另一份正式/用户数据。

## 5. 回滚

回滚优先恢复最近完整备份或快照；不得以删除单个 sqlite 文件代替恢复，因为 Raw、manifest 和四库版本可能不一致。回滚后重复 quick_check、FK check、manifest hash 和跨库身份检查。

## 6. 证据包

保存：命令和参数、SHA/build ID、版本输出、目录清单、manifest、四库 schema/version、quick_check/FK 结果、初始化日志、失败日志、回滚日志、进程列表和端口/句柄状态（Windows）。
