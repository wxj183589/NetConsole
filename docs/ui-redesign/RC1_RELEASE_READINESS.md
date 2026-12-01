# RC-1.1 发布就绪度

**BLOCKED**。连续八小时综合稳定性和独立 Windows 安装验收待完成。

| 发布门槛 | 当前结论 |
| --- | --- |
| MESH | 186 个定向用例通过，同源语义 SHA 一致。宽窗口单次仍约 31 秒和 2 GiB。发布前需同机同源复测、分位延迟、取消、点数、事件数及资源峰值。 |
| AP 组 | 单 AP 实时采集通过到 Electron 右栏。双 AP、组织关系和现场联动待验。 |
| 五类采集追溯 | 沿用现有桌面会话与任务中心。使用任务 ID、设备 UUID、时间、状态、日志和产物核对真实 Worker 结果。人员账号与身份认证已按产品决定移出发布范围。 |
| CSV 与批量 | 原生选择、冲突预检、确认读回及另存哈希通过。两台设备按主 IP 批量编辑成功。连接逐设备终态已复验，批量刷新汇总与逐条结果的完整对照待验。 |
| 凭据、Excel、下发 | 凭据风险保持开放。Excel 与配置下发、回滚已记录设计边界。 |
| 八小时 | 原两项试验提前退出，结果 FAIL。独立数据根内的组件和候选包复跑于 17:22 启动，综合负载八小时运行待取证。 |
| Windows x64 | 冻结候选 `1b7046ee` 的 Full Installer 构建、发布清单和 packaged smoke 通过。Authenticode 为 `NotSigned`。独立安装、升级、卸载与跨屏 DPI 待验。 |

在可登录的隔离 Windows 快照内核对安装器哈希，验证首次安装、中文及空格数据路径、隔离样本迁移、升级回读、卸载保留和重装。记录安装日志、应用身份、HKLM 指针、数据文件哈希和 ACL。现有断网 Windows 10 1909 镜像已完整克隆至 RC-1.1 专用目录。VMware Authorization Service 停止，当前权限无法启动该服务，虚拟机启动与快照均失败。

冻结候选安装器为 `NetConsole-Full-1.5.20.0-1b7046ee-x64-setup.exe`，159,853,462 字节，SHA-256 为 `b0989bccb8fd873a1fe8e3b7af785de45be80ce3de7d42f9f91a00d5706c64c8`。Installer、Backend、Renderer 与 Electron 启动日志记录的 Git SHA 一致，`PACKAGED_DIRTY=false`。制品及发布清单位于 Workspace 的 `reports/tests/rc-1/windows-candidate-1b7046ee`。后续验收记录以文档提交保存。

`PRODUCTION_DATA_MODIFIED=0` · `ORIGINAL_DEV_DATA_MODIFIED=0` · `DATABASES_REMOVED=0`

[阶段报告](RC1_FINAL_REPORT.md) · [验收矩阵](RC1_ACCEPTANCE_MATRIX.md) · [问题与契约](RC1_ISSUES.md)
