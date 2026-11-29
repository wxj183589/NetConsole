# Phase 5.2 导出

通过 Windows 原生对话框保存中文文件名。Ground JSON 取消未提交任务或生成目标文件，同名覆盖走原生确认。

| 文件 | 实测 |
| --- | --- |
| 任务 CSV | 3,221 B，SHA-256 `d0c7ed2ba2e8b912e77d36235a1985f055e440717ff09a2c2b23189d3647228e` |
| 任务 JSON | 3,926 B，3 台设备，SHA-256 `f523b1cea2d4e56526fbd5964226358a1646e450bf6a6de9cb5a8ecd4d3bb837` |
| Ground JSON | 464,426 B，440 条，覆盖后 SHA-256 `95aee4c5d781df345849f32c8f1b1e2ea785597fa5f8600cf4059c759349d2b9` |
| 归档 Syslog ZIP | 18,360,146 B，16 个成员、19,043 行。16 个成员均与 HZL9 源 ZIP 字节相同。SHA-256 `37e04d554c42a057b6aa2da605623067b7288ce94ad9d0f8306ecb35a13113b9` |
| 配置版本 JSON | 988 B，两个真实运行快照，SHA-256 `ec28f8d62acf08721758b0a39a9ec30e654e527c1d49785e847e04f65f234f2f` |
| 配置差异 JSON | 1,198 B，SHA-256 `826b40ad2723476a3378c7a0e4ed52ce1f88e1ed0231dfd8fff8a19e504b6b17` |
| 配置差异 TXT | 0 B，同摘要比较无差异 |
| 原始运行配置 TXT | 4,976 B，SHA-256 `4923fc161eaa9318bf5b58ac07fbbe21dd7a5570bfe583ac9a208888cbd5e3a6`，等于 AC 采集时的文件摘要 |

Ground JSON 按现有过滤条件流式写入。原始 Syslog ZIP 限单一就绪归档的已登记文件，不提供任意时间裁剪。未实现未归档 Syslog、Heartbeat、MESH 和 Quick Ping 的原始导出。
