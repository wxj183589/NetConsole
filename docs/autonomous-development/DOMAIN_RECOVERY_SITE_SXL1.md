# 绍兴 1 号线恢复报告

原注册 ID 为 `sxl1`。原始来源为 `D:/NetConsoleData.pre-1.5.24-20261209/sites/sxl1`，既有迁移候选为 Workspace `test-data/NetConsole/v124-final-root-candidate/sites/sxl1`。正式局点已登记至 `D:/NetConsoleData-124/sites/sxl1`。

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

## 正式登记与回滚

正式登记经 2→3、撤回 3→2、再登记 2→3 三步。撤回恢复原 Registry SHA-256 `f5924f0c09ad2d31af2b4a1579eeed0e967abc829b5c5fbcdf563cb7f17a3eb5`。正式只读复核与再登记收据一致，当前 Registry SHA-256 为 `c267c27f6e49f2785039cad8b1ccd1e583209ce5d8a2f9c50d343053c1981211`。

正式目录 34 个文件逐项匹配最终清单的长度和 SHA-256。12 个 SQLite 文件的 integrity_check 与 foreign_key_check 均通过，3 个 ZIP 的成员 CRC 均通过。正式设备数为 0，主库 SHA-256 为 `72f84e974988a4526ed5ead02521005a9b047ea92a75ac50d8aba5556f7da59d`。最终准备收据 SHA-256 为 `e0a8d1a6c692af39a5059eecfca91f77ecbbd0b2fa5cf9cd962eb9bde69f0cfb`，含 3 条已重定位的 MESH 路径。两次安装版进程重启证据覆盖隔离根，正式根应用启动和业务交互待验。

[七站总体报告](DOMAIN_RECOVERY_OTHER_SITES.md)

## 正式安装态复核

正式安装版 1.5.24.0 已切换至本站并完成设备读回。验收后恢复原活动站 hzdt-09，正常退出。进程及重启覆盖范围见 Workspace 收据 `test-data/NetConsole/_runs/domain-recovery-1524/formal-installed-five-sites.json`，SHA-256 为 `c4f4cda0fcb969b5f8fbaa85f5e9504802a51e04ef42e219cdf080cad0a935bc`。
