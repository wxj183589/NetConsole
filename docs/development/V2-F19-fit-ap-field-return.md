# V2-F19 · T09：主机未有 FIT-AP，从机发现后受信回传

基线 `41c6ad9963a226339088c97ed0bc10e485bee710`。仅 NetConsole NC，Linux 云端 TEST，两套隔离数据根。不连接用户 Windows、现场设备或正式数据库，不上传真实原始数据，不打包发布。

## 为什么采用既有现场发行/回传

D26 普通 `lightweight` 内有 `ac_fit_ap_resources` 投影，但不含物理身份权威 `ap_entities`，既有轻量路径也不能把不同电脑分配的 integer 主键直接当作同一 AP 的身份。F19 不修改其契约。采用已经有的 `field_collection → collection_return` 和原三方合并：`ap_entities` 按物理 AP UUID，`ac_fit_ap_resources` 用实际唯一约束 `(ac_device_uuid, ap_uuid)`，插入由接收数据库分配本地整数键。原先只用 AP UUID 的字典会覆盖同一物理 AP 在不同 AC 的一条关联，本次修复。F18 原文交接保持独立，不参与创建 AP 身份、主体授权或交换解析。

## 实际入口、保护与验收链路

- 主机调用 Desktop 已有 `POST /api/v1/sites/{site_id}/export` 发行现场包；从机调用实际导入 API，保留稳定 site UUID、发行 baseline ID 和 source package ID。真实注册 D17 `ac_fit_ap_resources_refresh` / JobRunner 使用实际命令、解析与 AC 仓储，只替换本地合成 CLI 传输。发行/预检/导入调用实际 Desktop 鉴权、原 Task Center LocalProcessAdapter、注册后台 Worker 子进程；数据根间只做云端本地文件复制并比对整包 SHA-256，不声称物理跨机。
- 可选 HTTP/Worker `return_authority`：由主机独立持有的发行记录确定 `site_uuid`、`baseline_id`、`source_package_id`，由独立受信途径提供返回包的整档 `package_sha256`，必须显式指定目标局点。预检和后台执行均在新的私有、有界（512 MiB）的临时副本核验，不允许从刚收到的 ZIP 自填这些值作为认证。三项发行字段或 SHA 错误，或目标的实际 site UUID 不符，直接拒绝。不变更 ZIP 格式/默认入口；没有新桌面参数面板、数字签名或自动授权。未提供 pin 的旧调用仍可走原产品路径，不能把它报告为已钉住独立发行/来源。
- 将 D26 冻结的实际应用、数据、运行根与 Registry/锁范围复验应用到回传早分支，回传应用重新取得原导入锁并在取得后与恢复快照前复查；Worker 退出后独立只读对照。锁范围不等于冻结所有同时进行的业务读写，没有跨库统一原子事务的承诺。
- 实际主机起始无 FIT-AP。发送侧用 D17 合成发现一台物理 AP 在两个 AC 的资源（原业务收据），同份物理 UUID 有两条 AC 关联；同时主机有相同名称/IP 和 sender 本地 integer 编号、不同序列号/MAC 与 UUID 的独立 AP。回传后按两个 AC 从实际产品读 API 分别读回，且物理实体/资源字段、原主机 AP 和本机独有设备均保留。另一个局点即使含同 IP 也绝不适用该回包。针对基准有 AP、返回缺载的隔离合并对照：只计作忽略的退回缺载，不执行删除。
- 同包同 SHA 回放按既有审计短路；本次新增、更新、新任务、新文件均为 0，无新备份且不重复写原产品数据。新的独立返回 package_id 若 AP 业务内容一致，仍可经实际三方合并得出业务新增和更新 0；可以合法传回新的已完成任务历史，不能把新包等同于同包审计短路。
- 首次真 Worker 回归曾发现：复制任务库时，将**正在生成此回包的导出编排任务本身**以 RUNNING 带入了接收库，阻止下一次提交。现在只在发布用私有任务库副本，按实际可信 JobRunner 的当前 task ID、`site_export` 类型及非终态精确排除；不删源库、不给该任务伪造终态，不隐式清理其他任务。工作端可回查实际 COMPLETED，后续回包保留其他已完成导出记录；已保存的业务采集轮次仍可对照。

## 边界

不是默认轻量增量，不是任意多机/任意故障的一揽子通过。实际不同机器、两边独立为**同一**物理序列号分配不同 AP UUID 的冲突对齐、现场/Windows/Electron、用户界面端 pin 录入、任意远端未完成任务和生产运行均未在本切面验收。原有回传格式可能包含范围内的原始文件及任务历史；此处回包只含本次生成的合成数据，未将真实现场包纳入测试或交付，不能宣称该格式已成仅业务字段的脱敏包。

测试入口：`tests/test_v2f_fit_ap_field_return.py`。

最终：专项 2/2，含 D26、旧轻量十次、D17、F18 的组 45/45；既有无 pin 用例 5/5：同步 APPLYING 在启动时恢复、APPLIED 启动保留、现场包基准失败回滚、既有现场回传三方合并、旧局点现场发行前审计。架构门禁 12/12（0 finding、0 waiver），Ruff 和 Git 差异检查通过。
