# RC-1.1 发布就绪度

**BLOCKED**。当前缺少可信人级执行人审计、连续八小时综合稳定性和独立 Windows 安装验收。

| 发布门槛 | 当前结论 |
| --- | --- |
| MESH | 186 个定向用例通过，同源语义 SHA 一致。宽窗口单次仍约 31 秒和 2 GiB。发布前需同机同源复测、分位延迟、取消、点数、事件数及资源峰值。 |
| AP 组 | 单 AP 实时采集通过到 Electron 右栏。双 AP、组织关系和现场联动待验。 |
| 任务审计 | 本机短期 token 只证明应用会话。五类采集需要已认证人员主体、不可变任务绑定和真实 Worker 结果。 |
| CSV 与批量 | 原生选择、冲突预检、确认读回、另存与产物 SHA-256 对照通过。批量混合成功与逐台终态待验。 |
| 凭据、Excel、下发 | 凭据风险保持开放。Excel 与配置下发、回滚已记录设计边界。 |
| 八小时 | 原两项试验提前退出，结果 FAIL。独立数据根内的组件和候选包复跑于 17:22 启动，综合负载八小时运行待取证。 |
| Windows x64 | `8f2284cd` Full Installer 构建、发布清单和 packaged smoke 通过。Authenticode 为 `NotSigned`。独立安装、升级、卸载与跨屏 DPI 待验。 |

在可登录的隔离 Windows 快照内核对安装器哈希，验证首次安装、中文及空格数据路径、隔离样本迁移、升级回读、卸载保留和重装。记录安装日志、应用身份、HKLM 指针、数据文件哈希和 ACL。现有断网 Windows 10 1909 镜像已完整克隆至 RC-1.1 专用目录。VMware Authorization Service 停止，当前权限无法启动该服务，虚拟机启动与快照均失败。

安装器为 `NetConsole-Full-1.5.20.0-8f2284cd-x64-setup.exe`，159,850,752 字节，SHA-256 为 `7cb43e0b7b138d5002e7964a965002617d5f3e71fbe64269dd4c5596514a8880`。Installer、Backend、Renderer 的完整 Git SHA 一致，`PACKAGED_DIRTY=false`。制品及发布清单位于 Workspace 的 `reports/tests/rc-1/windows-candidate-8f2284cd`。

`PRODUCTION_DATA_MODIFIED=0` · `ORIGINAL_DEV_DATA_MODIFIED=0` · `DATABASES_REMOVED=0`

[阶段报告](RC1_FINAL_REPORT.md) · [验收矩阵](RC1_ACCEPTANCE_MATRIX.md) · [问题与契约](RC1_ISSUES.md)
