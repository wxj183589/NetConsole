# DOT-V2-DB-FITAP-ROG-REMEDIATION-CHECKLIST

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## ROG 执行建议（Dot 不直接改 nc-v2）
| 优先级 | 问题 | 建议 / 验收 |
|---|---|---|
| P0 | Navicat旧引擎11 | 升级/更换 SQLite ≥3.37 的管理工具，用同一复制集复验；保留 STRICT 和数据库；不要降级schema、改Writable_schema或重建 |
| P0 | Product顶层设备列表含 FIT-AP | 在明确普通 inventory scope 进行服务端过滤（分页、搜索、组织、导出和计数在过滤后）；Renderer 防御性过滤；不全局删除 native catalog FIT-AP 能力。杭9 117、杭10 76 非AP设备，AC子列表683/950，精确数量验证 |
| P0 | 普通退役及选择型批量边界 | 区分普通管理与AC子资源授权，拒绝普通 AP CREATE/PUT/DELETE/batch/导入；对正确的AC子资源操作单独保留明确业务入口、确认、历史身份和关系。已有普通POST/PUT拒绝无需重复 |
| P0核证 | 9001孤立AP及SYSLOG RAW_ONLY跨库缺口 | 先确认 site来源/是否测试数据及Raw证据；隔离副本对账原收据、任务、会话、静态身份；不删历史、不猜ID。999001单独确认性质 |
| P1 | 普通采集目标解析允许孤立AP | 按业务审查实际owner，不机械禁止 AP 的必要探测/光衰；普通顶层路径不得无AC证据误入，专用AC/FITAP流程仍可用。纯resolver已复现，实际任务尚未验证 |
| P1 | 历史周期表缺失 | 旧快照历史证据UNKNOWN；使用最新原生扩展在独立VLAB验证 schema admission、历史回读、地址改址和换机，不强行迁移或虚构关系 |
## 验收状态
- PASS：本机16库、同名ZIP8库物理和局部FK，ZIP8/8与本机相同；安装版SQLite复现错误11；1/2整数身份及AC当前从属。
- PARTIAL：四库业务关系（9001），普通入口隔离（正式列表、普通退役、resolver实证）；待ROG决定并修复后复验。
- BLOCKED：聊天附件独立物化失败，未独立证明与本地同名ZIP一致；历史实际 Navicat 单次弹窗所点连接未提供。
- NOT VERIFIED：最新 Product Windows GUI、安装工具升级后的实际界面、旧快照升级、Raw证据完整、真实采集和重启冷读。
不把 Navicat 读取成功当 V2 业务完整性，不把 D14/D15 原始未知事实变为推测关系。
