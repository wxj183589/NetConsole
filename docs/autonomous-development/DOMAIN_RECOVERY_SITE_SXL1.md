# 绍兴 1 号线恢复报告

原注册 ID 为 `sxl1`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/sxl1`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/sxl1`。正式启用状态待核验。

| 业务计数 | 原备份 | 候选 | 本轮隔离落盘后 |
| --- | ---: | ---: | ---: |
| 设备 | 0 | 0 | 0 |
| FIT-AP | 0 | 0 | 0 |
| LLDP Current | 0 | 0 | 0 |
| 双侧光衰 Current | 0 | 0 | 0 |
| 光衰异常事件 | 表缺失 | 0 | 0 |
| 轨交组织节点 | 表缺失 | 0 | 0 |
| AP 设计点位 | 表缺失 | 表缺失 | 表缺失 |

## 侧库和附件

候选清单 34 个文件，合计 31,507,451 逻辑字节。含 11 个其它 SQLite 文件、3 个 ZIP 和 19 个其它文件。按长度及 SHA-256 对账，33 个清单文件与原备份相同，主库有预期的 Schema 迁移差异。文件一致性覆盖清单内附件，业务引用完整性仍须回放。

源主库无设备记录；已有归档和侧库。
本轮无单独登记的缺件数量。

## 安装态与回滚

磁盘隔离升级及独立进程注册、撤回、再注册通过。安装版 1.5.24.0 首次启动因隔离根缺少 \`runtime_mode.json\` 失败。仅在隔离根补充 development 环境标记后，两次独立启动（PID 63996、21344）均达到 Renderer 就绪，Backend、Renderer 和托盘均读回 \`sxl1\`。两次均收到后端关闭确认，退出码为 0。

退出后独立 SQLite 只读检查读回 0 台设备、Schema \`2026.12.08.lldp_device_identity_v1\`、quick_check 为 ok、外键违规为 0。安装版启动与活动局点读回为 PASS（隔离根）。手动业务交互及正式根验收待执行。

证据保存在 Workspace 的 \`test-data/NetConsole/_runs/domain-recovery-1524/sxl1-stage/installed-startup-profile.json\`，SHA-256 为 \`8c09658f248046cef7ff3f8d22ab7edeb93427ce273d0272ae8f00a74abeb80b\`。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)
