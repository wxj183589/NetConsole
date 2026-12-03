# 设备能力矩阵

| 虚拟设备 | 本轮连接 | 本轮读取和配置能力 |
| --- | --- | --- |
| H3C S6850 交换机 | SSH PASS | 已验证运行态读取、预览、持久化备份、两接口描述下发、回读与独立恢复。Stage 4.1 有实机 sysname 证据。 |
| H3C AC | SSH PASS | 配置下发、回读验写与自动恢复在当前适配器中为 NOT_SUPPORTED。 |
| H3C FIT-AP | Telnet PASS | 当前适配器配置能力为 NOT_SUPPORTED。设备通用配置模式未判定，远程控制台保留原实验状态。 |

支持范围限于许可名单中直连 SSH 的 H3C 实验交换机。其他型号、版本及厂商没有本轮验证证据。证据见验收目录下 `live-capabilities.json` 和 `live.json`。
