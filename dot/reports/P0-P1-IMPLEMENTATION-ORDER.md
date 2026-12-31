# P0-P1 Implementation Order

核验日期：2026-12-31（UTC+08:00）  
当前结论：**P0 仍未形成 RC1；P1 证据门禁未关闭**

## 已落地到本 Worktree

1. W313-01：核对 A187/F199 的 patch-equivalent，确认 A188/B214/C192/C193/D194/E211 的当前等价/替代状态；不重复开发已有等价补丁。
2. F200：修复 H3C RFC3164 年后 header，将年份放回设备时间文本并拆出真实 hostname/app tag；保留 Raw 与旧 Facts pre-year 冷读 projection。提交 `e8378e66566abdcaca2de1d9ecd2c4fd8a14e774`。
3. FIT-AP 普通入口：默认 inventory 排除子资源，单/批普通退役拒绝 FIT-AP，保留 AC 子资源和专用采集路径。提交 `3b2570f5b6d508eedb94e5f3d76b8d687a0d686b`。

## P0 顺序

### P0-1：正式 `nc-v2` 选择性集成

由正式集成者基于最新 `github/nc-v2` 再核对当前提交、调用者、消费者和保护分支后选择性集成。本 Worktree 只允许推送 `dot/w313-convergence-20261231`，本轮未修改 `nc-v2`、`main`、`nc-v1`。

### P0-2：F200 精确真实 Raw 重放

取得固定修复 SHA、完整 NDJSON/Raw manifest 和隔离 VLAB runner；逐条核对 9,693 条输入数量、顺序、字节 SHA、hostname、年份、专用 WMESH 字段、Raw receipt、Facts 和 History。先完成 parser replay，再完成 Product 四库 readback；两者不能互相替代。

### P0-3：十类 Product 入口闭环

按 `COLLECTION-ENGINE-10-MATRIX.md` 逐项在用户实际入口运行：Electron Main/Preload → Catalog → Owner/Scheduler → Task → Raw → Facts → Current/History → Renderer。每项都要有 stop、drain、cancel、recovery、资源句柄释放和异常冷启证据。

### P0-4：四库当前快照闭环

在隔离的 V2 数据根对 Static/Dynamic/Tasks/History 做只读健康检查和真实任务 readback，核对 integer identity、source/generation/session、Raw receipt、Facts 和 Current/History。9001 既有关系缺口先核证来源，不补写猜测身份。

## P1 顺序

1. Syslog TCP/UDP 长生命周期：部分 bind、重复启动、停止排空、Electron 退出、文件句柄和端口释放。
2. 统一 scheduler/owner 的 10 类消费者回归：特别区分 TEST_ONLY、OFFLINE_REPLAY 和正式 Product。
3. Windows/Electron 打包、安装、升级、卸载、Portable/NSIS 与用户入口 smoke；不能用 Python 通过代替 GUI 通过。
4. 性能、并发、异常恢复和长稳；至少在真实规模数据上证明不会将局部 PASS 扩大为全站 PASS。
5. 完成验收矩阵、残余风险和现场回执后，才评估 RC1。

## 明确不做

本轮不引入 DHCP/租约模型，不改变四库 Schema 以适配 Navicat 3.35.5，不迁移 V1 历史数据，不扫描 `E:/1`，不连接真实设备，不借用其他 Worktree 数据。

## 交付门槛

在真实 9,693 条 Raw、Electron/Windows、四库 Product 闭环、现场设备和必要长稳证据完成前，状态保持 **PARTIAL / BLOCKED / NOT_VERIFIED**，不得宣称 RC1 或生产通过。

