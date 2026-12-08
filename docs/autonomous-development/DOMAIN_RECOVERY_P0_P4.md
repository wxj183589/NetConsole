# NetConsole 1.5.24 数据恢复 P0–P4

2026-12-09 现场基线。安装器注册表 DataRoot 指向 `D:\NetConsoleData-124`。核对正式站点、两份原始备份、DEV 与 `staging/v124-dual-site-deploy`。核对以 SQLite 只读连接为主。基础库使用 immutable 读取前检查了非空 WAL。正式杭州 9、10 两个 devices.db 的 integrity_check 均为 ok，现场两个站点和 demo 的 foreign_key_check 均返回 0 行。

| 任务 | 杭州 9 号线 | 杭州 10 号线 | 状态 |
| --- | --- | --- | --- |
| P0 设备与 FIT-AP | 正式设备 117、接口 1076、FIT-AP 189、Radio 378 | 正式设备 76、接口 3240、FIT-AP 948、Radio 1896 | PARTIAL，两站 AP UUID、MAC、序列号键各自无重复。杭州 10 原备份有 3513 条接口待逐键核验 |
| P1 统一身份 | 索引实体 698、MAC 别名 2371 | 索引实体 979、MAC 别名 4742 | PASS，定向代码回归。正式性能仍待验收 |
| P2 LLDP | 251 条交换机邻居、189 条 FIT-AP Current、341 条 FIT-AP 变化历史 | 1026 条交换机邻居、948 条 FIT-AP Current、757 条 FIT-AP 变化历史 | PARTIAL，杭州 10 备份分别有 1035 条交换机邻居、1585 条 FIT-AP 历史，差额须确认是否由保留策略造成 |
| P3 光衰 | 662 条 Optical Current、88 条异常事件 | 1975 条 Optical Current、131 条异常事件 | PARTIAL，杭州 10 已恢复 2 条历史事件 |
| P4 轨交工程 | 30 个组织节点、55 条已恢复名称、2 个设计项目、3 个版本、870 条设计点版本记录、2 条实际 AP 关联 | 31 个组织节点、4 条 AP 工程记录，正式库未初始化设计表 | PARTIAL，杭州 9 名称增量已正式提交，区间和附件核对待完成 |

## P1 AP 身份缓存与 P2 LLDP

Core 已按局点和 Current AP / Peer 匹配语义维护版本化共享缓存。批量 SQLite 查询保留在缓存 miss 与刷新路径。暖缓存回归验证零 SELECT。不同进程通过既有 Core API 共享快照，避免维护第二套 IPC 缓存。轨道交通关系仍由 Core 查询正式组织和设计关联。

本轮修复缓存来源版本遗漏 `trackside_ap_lldp_revision` 的问题。交换机邻居变化后会重取上下联端口、接入站点等已访问上下文，AP Identity revision 不需要一起重建。原有站点隔离、精确 MAC、冲突和 stale 语义继续沿用。涉及 AC/FIT-AP、Trackside AP、Ground、MESH、Online MR、基础资料、Network Tools 和 Export，按 L3 交付。现有用例和新增回归覆盖 Identity revision 固定时的端口刷新、批量查询、LLDP 保留与光衰端点。分支 53 passed，Ruff PASS。完整消费者 Gate 和正式 Electron 性能待执行。

杭州 9/10 的上述交换机当前邻居全部为 present。这个计数只描述正式快照，现场邻居失联和恢复的行为由现有回归验证。

杭州 10 端口用 `device_uuid + interface_name` 对账。备份独有的 273 条接口都属于正式库不存在的旧设备 UUID，共 39 台。备份和正式设备同为 76 台，其中只有 34 个 UUID 相同。设备 MAC、序列号及身份沿革待逐台核验，旧端口保留在原备份。LLDP 以本端 UUID、接口、scope、Chassis ID、远端接口核对，备份独有 10 条，均缺 Chassis ID，现有 Current 和 History 均无对应复合键。9 条同批样本来自 2026-11-10，1 条来自 2026-10-28。保留原备份，当前轮询的完整性与邻居身份待补证。

## P3 光衰与 Excel

原始工作簿位于用户桌面，隐藏元数据确认 `site_id=hzl10` 和导出时间 2026-12-06T14:08:02+08:00。SHA-256 为 `c51d07b591c872f36a866eb4a387b6cc7790b756c98ed751e8ccc039b64c5f37`。

- 轨旁业务明细 966 行。AP MAC 精确映射正式 FIT-AP UUID 659 行，2 行 MAC 无匹配，305 行没有有效 AP MAC。有限数字样本分别为 AP 侧 650、交换机侧 715。当前异常页 36 行均能匹配正式 AP，处理页 173 行中 172 行匹配。
- 业务页只有一列最后采集时间。导出实现映射业务行 `updated_at`，缺少分别证明每侧读数与时标的输入。室内交换机列常显示站名。只有 AP MAC、站名和端口的行需进入待核验范围，等独立设备 UUID、精确端口和采样时标可以共同追溯时再写端点。
- 处理页记录 133 个首次读数、89 个恢复读数，没有人工备注或处理完成时间，也无独立恢复时间列。两份 A 级备份各有 161 条事件，正式有 129 条。按事件 UUID 对账，备份独有 37、正式独有 5、共有记录中 22 条指定事实字段不同。备份独有 27 条已恢复、10 条仍打开。需先按 AP UUID、异常侧、异常发生时间、交换机 UUID / 端口鉴定重复及状态冲突。
- 杭州 10 正式 Current 端点来源分布为 AP 诊断 947、交换机原始日志回放 694、交换机登记快照 334。已有 previous 时间分别 943、673、334。来源时间的最大值分别为 2026-11-10T16:10:10、2026-10-26T01:16:00、2026-10-25T02:46:22。Excel 中较新的业务汇总提供了现场重新采集的优先范围。

杭州 10 备份独有的 37 条事件中，2 条 AP 侧已恢复事件通过 AP UUID、MAC、序列号以及正式 `optical_history` 的起止时标与收光值逐项验证，与同 AP 既有事件窗口无重叠。正式独占事务提交后事件数 129→131，保留两条事件原有的待处理状态。其他 35 条保留在原始备份，其中 1 条 AP 侧窗口重叠、24 条交换机侧精确端口缺证、10 条原事件仍处于 OPEN。98 张表完成对账，变更限于事件表、相关 SQLite 自增序号和业务/事件版本各递增 2。完整性与外键检查通过。备份实际回灌至隔离库并核对全部数据，原始备份 SHA-256 前后相同。证据为 Workspace `reports/maintenance/v124-hz10-ap-events-1aeea699/receipt.json`。

## P4 工程名称增量预演

DEV 的杭州 9 一期设计来源见 DevStatus 2026-12-06 交接及产品提交 `92615cf9c7c47f4cfdf0b7b9f3330e2e198d8264`。设计项目、版本、点位和实际关联的总量与正式相同，DEV 有 55 条工程或历史名称，正式为 0。增量脚本要求相同 node_uid、类型、代码与正式名称，受原表约束保护。使用真实目标表结构在内存执行首轮 55 条、二轮 55 条已存在，FK 0、integrity ok，rollback 后候选集合回到初始状态。

```powershell
python -m scripts.maintenance.preview_rail_node_alias_recovery D:/NetConsoleData-dev/sites/hzdt-09/db/devices.db D:/NetConsoleData-124/sites/hzdt-09/db/devices.db
```

杭州 9 正式库已通过独占事务完成 55 条名称写入。单库 SQLite Backup API 生成回滚备份并在隔离数据库回灌，恢复后 104 张表的 Schema 和内容指纹均与写入前一致。正式提交后复查 104 张表，唯一变化为 `rail_infra_node_name`，integrity_check 为 ok，foreign_key_check 为 0。DEV 来源与两份原始备份的 SHA-256 前后相同。本轮名称增量没有关联附件。证据保存在 Workspace `reports/maintenance/v124-hz9-node-alias-ad99f86c/receipt.json`。

区间和方向应从已确认的工程版本及附件逐项核对。杭州 10 的设计表仍缺经证实的成套来源。

`PRODUCTION_DATA_MODIFIED=1`，`DATABASES_REMOVED=0`。

## 其他局点的源数据

正式根包含杭州 9、杭州 10 和空白 demo。另 7 个局点在原备份中存在，各设备库外键核对均返回 0 记录。现阶段这些局点缺独立正式目标，按备份源到 1.5.24 Schema 的迁移流程继续核对。

| 备份局点 | 设备 | FIT-AP | LLDP Current | Optical Current |
| --- | ---: | ---: | ---: | ---: |
| 绍兴 1 | 0 | 0 | 0 | 0 |
| 宁波 10 | 116 | 914 | 1064 | 1826 |
| 宁波 12 | 100 | 994 | 1173 | 3788 |
| 宁波 1 | 122 | 685 | 773 | 0 |
| 宁波 6 | 164 | 602 | 918 | 0 |
| 杭州 4 信号 A 网 | 2 | 0 | 0 | 0 |
| 杭州 4 信号 B 网 | 1 | 0 | 0 | 0 |
