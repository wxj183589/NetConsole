# W313 Mainline Convergence

核验日期：2026-12-31（UTC+08:00）
工作区：`D:/study/NetConsole-Workspace/worktrees/dot-w313-20261231`
分支：`dot/w313-convergence-20261231`

## 结论

总体状态：**PARTIAL**。本 Worktree 已把可安全选择的等价补丁、F200 修复和 FIT-AP 普通入口边界收敛到当前分支；这不等于已写入 `nc-v2`、Windows/Electron 已验收或真实设备已通过。严格口径 `FULL=0`，RC1 **NOT READY**。

本报告对应的源码提交为：

- F200：`e8378e66566abdcaca2de1d9ecd2c4fd8a14e774`
- FIT-AP 普通入口修复：`3b2570f5b6d508eedb94e5f3d76b8d687a0d686b`
- W313 审计提交：`48fc8086d97670b12e8512e3f1b7b14274eacce4`
- W313 审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`
- 用户提供历史主线 SHA：`be6704d1500ffb2ed28eccae52a3dc32523bb413`；该 SHA 是当前 Worktree 祖先。

## W313-01 任务收敛矩阵

“当前等价提交”表示当前分支存在祖先提交或已核实的 patch/tree 等价；不把原始任务 SHA 改写成已合并 SHA。

| 任务 | 原始/分支 SHA | 当前等价或替代 SHA | 结论 |
|---|---|---|---|
| A187 三源显式停止 | `f11707f2832412bf2d483333f40ddc6e1230e976` | `9d2b3510358de1e63dd688dca97a763170a42bbb` | patch-equivalent，当前分支祖先；代码/测试已在当前历史 |
| F199 native probe pause | `aad02dff0f8b706724ab10783edcf71170185053` | `3b7374d35b5b3b7070f474f8acbdab1e77c0db79` | patch-equivalent，当前分支祖先 |
| A188 Offline MESH stop | `bbc7a2c52a02ad82f601caad2d8f61f2f7966803` | `be6704d1500ffb2ed28eccae52a3dc32523bb413` | patch-equivalent，当前分支祖先 |
| B214 FIT-AP 跨设备地址隔离 | `f720ceecaf765eff3f861914e85b0264c59ff75d` | `8f9d4b7231cc3e3610e63c64a2668a757495fc30` | patch-equivalent，当前分支祖先 |
| C192 AC 历史切换身份 | `3e1eff44b1f52a6219446c597245ca0c84c1715e` | `55bef44f6ae7ca1595de521d01aa6bae9e1d4d27` | patch-equivalent，当前分支祖先 |
| C193 FIT-AP 当前详情身份 | `e22fa7468efa43c06b2576f8afa6a51c0a3d4fa1` | `1db9395df12a60126b156f0edf096a437899b4e0` | patch-equivalent，当前分支祖先 |
| D194 轨旁 LLDP 地址代次 | `d886c07a63b40c1e05f5e894b156f50684dc7cd1` | `e00d57e8f0ff1b76c9798dea10e1bd31eaeb4d99` | patch-equivalent，当前分支祖先 |
| E211 跨换装历史 | `5e607bab1ce0ac363b1fbea2f0d31bf57372bd49` | `38ce558ed0ef082fecd8932d13ae71c19200970a` | cumulative replacement；相关三文件 tree-equivalent，不宣称原始 SHA ancestor |
| F200 H3C RFC3164/旧 Facts | 原始 `08dfcde6c284d0f890cc415b8d18603c0337c3d6`；分支 tip `dbeea5b75285b12b3a34fc032a9ae000d64dfe07` | `e8378e66566abdcaca2de1d9ecd2c4fd8a14e774` | 从本地聚合提交 `4e326890e7ac56a7f28178f9f6d227afa01e189b` 选择性带入并完成当前回归 |

任务分支的远端 ref 仅用于核对来源；本报告不修改 A-F 工作区，不合并 `main`、`nc-v2` 或 `nc-v1`。

## F200 当前行为

基线可复现错误：

```text
<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready
```

审计基线曾解析为 `hostname=2026`、`app_name=DOT-HOST %%10WMESH/5/MESH_LINKUP`。当前修复后为：

```text
timestamp=Dec 21 17:18:50 2026
hostname=DOT-HOST
app_name=%%10WMESH/5/MESH_LINKUP
message=ready
```

当前修复保留 Raw 字节；`_payload_fields(..., _pre_h3c_year=True)` 仍产生旧 Facts 的 `reported_hostname=2026`、`reported_app_name=DOT-HOST %%10WMESH/5/MESH_LINKUP`，用于历史冷读兼容。无显式 UTC offset 的 H3C 文本不被伪造为 aware instant；`received_at` 仍由 Raw receipt/运行时输入负责，不能用 parser 的设备时间替代。

## GitHub 同步边界

当前远端名称为 `github`，地址为 `git@github.com:wxj183589/NetConsole.git`。本轮推送命令已成功创建 `dot/w313-convergence-20261231`；随后安全尝试 SSH 独立回读：

```text
git ls-remote github refs/heads/dot/w313-convergence-20261231 refs/heads/nc-v2 refs/heads/main refs/heads/nc-v1
```

结果：**BLOCKED**。本机 OpenSSH 在受限环境中无法读取/验证 `known_hosts`，返回 `Host key verification failed`；没有使用关闭主机校验的方式绕过。只读 GitHub API 随后确认分支存在，并确认远端提交 `55aa0c52c1d091ac2106e889d7e836300780bf73` 的提交内容与本地一致。因此：push **PASS**，SSH `git ls-remote` **BLOCKED**，API 回读 **PASS**；本地 tracking ref 仍不当作远端实况。

## 验证边界

- Python 3.13 定向 Product/API 测试：PASS，见 `VERIFICATION-RECEIPT.md`。
- Electron Renderer/Windows 安装包：NOT RUN。
- 真实设备、真实 AC/FIT-AP、现场 H3C 报文：NOT VERIFIED。
- 9,693 条真实 Raw 全量修复后重放：BLOCKED/NOT_VERIFIED；详见 `F200-REAL-RAW-REPLAY.md`。
