# 两线 SNMP 现场补录清单

状态 BLOCKED。用户确认当前只有历史资料，缺少现场内网和其他凭据来源。按局点和稳定 UUID 核对正式设备，杭 9 的 116 台和杭 10 的 76 台全部命中先前缺失清单，已配置 Community 数为零。

现场工作清单位于 `test-data/NetConsole/v124-hangzhou-final/phase2-snmp-field-checklist.json`。设备名称、地址、型号、协议启用状态和待办明细留在本机。最后验证时间为空表示尚无实测。既有来源检查见 [1.5.24 凭据审计](../archive/acceptance/2026-12/V1.5.24_SNMP_CREDENTIAL_AUDIT.md)。

现场操作使用设备编辑器的本机凭据保存入口。已有批量更新流程需先按设备 ID 预检，再核对局点与 UUID。批量敏感输入保护、现场只读 GET/WALK、分 OID 解析和重启持久化仍待授权现场验证。本轮恢复 0 项。
