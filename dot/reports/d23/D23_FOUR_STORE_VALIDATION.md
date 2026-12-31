# D23-04｜四库引用核验准备与执行清单

**本报告状态：READY_CHECKLIST；正式候选四库验证：WAIT_SCHEMA_CANDIDATE / NOT VERIFIED。** 本轮不重新实施 D22 的测试用 Schema、不运行其断言、不创建模拟现场数据。若 ROG 提供实际候选 SHA，先由 D23-02 核查候选 DDL、Repository、初始化和四库入口，再依下述条件在独立环境运行。以下逻辑字段是验收语义，不能据此假定候选的物理列名或自行生成正式 DDL。

## 1. 固定证据和实际增量

- 当前远端首次回读 nc-v2：`b79cd3d007f6d615e7b3121d18fc2a1e10bfac16`。相较 D22 初始基线 `4bde678191d2451ed9ec055d6448d7e710719b84`，仅 `tests/test_v2_product_runtime_ac_resources.py` 变化。实际 Git blob SHA-256：`e65a0a327c0c9ae89bc8e553ec0c13cb7cdb6505cf5667b76212aff18daa0654`，并发 exact-stop/close-index recovery 测试资产，并非新 DDL、正式四库接管或本轮测试 PASS。
- D22 固定交付 `49eaf964be63fcf5d14dbf27a6e9b3a346222147:dot/reports/d22/D22_FOUR_STORE_VALIDATION.md`，SHA-256 `3e518dcb8e959356b8b1cc36b1eaaf002e7952f82c3358f66f4116554756fbca`。四物理文件 44/44 断言（15 正向 +29 反向）；3 tasks/3 合成 receipts/4 facts/4 Current、跨进程只读冷启，属于**历史 FOUR_STORE_CONTRACT 合成演示**，不是当前正式候选。已逐 blob 核对报告摘要，未重跑。
- 同提交 `D22_NEW_SCHEMA_ADAPTATION.md`，SHA-256 `aa7bcdacd10404f2d6afdc1e99ff00c60763a2235a19db7c71a8eb99bcd78d6e`。真实匿名结构 1826/1826、1633/1633 关系、193 对数值重叠、16/16 反例；仅 D22 独立 Static 原型，不能直接写入正式候选。
- W329 `178f9914207b1a723ffeea1203a9143502e9f398:W329_FOUR_STORE_REFERENCE_AUDIT.md` SHA-256 `817a86a8bd52a758bd88de3548f532e3dd34f2302475cef28e338df231390590`；`W329_TEST_REPLACEMENT_MATRIX.md` SHA `52ea9b23a75bea20af739be103517c8d1fd422b400de3e9fa6f3e9e5d6b23851`。W329 描述旧 devices 混合模型、裸 device_id、AP address_id、旧 Raw/compat UUID 及分表影响，不等于候选已落地。用户最新范围优先于 W329 的 DHCP/旧迁移建议：不研究 DHCP、不搬旧历史、不引入统一复杂签发。
- 方法：读取上述固定 Git blob 原字节并计算 SHA；仅比对 Git diff 文件列表。不连接原现场、不修改任何源数据或 Schema。

## 2. 逻辑身份及跨库映射

通用目标规范形状 `(site_id, entity_kind, entity_id)`，或同等约束的分列（kind + device_id / fit_ap_id），非适用分列必须为空；业务已明确是 `ac_id`、`fit_ap_id` 的专用列可以整数引用，但调用和站点范围须可证明。禁止仅依据整数、先找哪个实体、IP、MAC、名称或序列号猜目标类型。AC 是普通设备的 kind=ac；AP 是独立实体。两表 id=7 可以合法并存且不相互继承历史。源绑定也需含站点和实体域/明确业务类型，source/generation 不得替代实体身份。

| 层 | 必须映射的语义 / join 键 | 实际验收要求 | 数据支持范围 |
|---|---|---|---|
| Static 普通设备 | site、DEVICE + device_id、kind、retired；普通端点地址与角色原合同 | devices 只容许普通类别，AC 保持普通设备；相同 AP 数字不影响普通 CRUD、批量操作或端口/地址；普通列表绝无 AP | D22 杭9=117、杭10=76；普通档案完整属性并非已核证 |
| Static FIT-AP | site、FIT_AP + fit_ap_id、parent AC kind=ac/ac_id、retired、有关联证据的归属修订 | 每个已确认 AP 有正确 AC；无父、错种类、跨站、当前失效 owner 拒绝活动写/采集；零子 AC 合法，不能硬删有效子关系；不要物理删历史 | 683/950 AP；每站3 AC，子分布0/189/494及0/0/950；孤儿 9001 UNKNOWN 不强行拼接 |
| Static Radio/WLAN | site + fit_ap_id + radio_id/index，wlan_id/key 及其严格父链 | 同 radio_index/SSID/key 允许在不同父 AP；不得跨父误写；退役不误删 AC/AP 历史 | D22 真实结构无权威静态子键，留空 NOT VERIFIED；合成父链不升级 |
| Dynamic AP online / resource | typed AP subject，observed_at、source/generation、原观察引用，observed_ip 可空 | 值/缺失/未决状态区别，当前观察只能被更新鲜有效同域事实更新；单次缺行不等于退役；IP 只来自真实已证 AC 新观察，不作 identity | 两站没有新模型在线实测；D18/Golden 仅历史关系和未决语义 |
| Dynamic optical | typed FIT_AP subject + 原 AC 归属 + exec source/generation + observation source/generation + epoch/时间语义（如已有契约）+ exact evidence | 不借 AC address_id 给 AP；需要直连时只用已核最新 AC IP 观察，缺有效观察拒绝直连；错 AP 或旧 owner/失败不能覆盖好 Current | 真实光衰字段和时点无输入；合成只验引用，NOT VERIFIED |
| Dynamic RADIO/WLAN | typed FIT_AP + radio/wlan 严格 owner 链 + 具体 field-family evidence | 只从该 AP 的确切已确认事实投影；未知 radio 不造实体；错 parent/field 族/证据拒绝 | 无真实命令及回包，NOT VERIFIED |
| Tasks | site、Task、Session、run/launch(若适用)、operation、scope、执行主体 DEVICE AC、source/generation、独立 subject 与 owner、观察源/代次及引用 | AC inventory 是一次实际 AC 任务，不按 AP 行虚构 Task；光衰任务的对象与执行/原观察出处分离；同源/不同源均以实际证据核证，不强行比数字；跨 site/type/owner/epoch 拒绝 | D22 只合成；实际正式任务未验 |
| Raw receipt | task/session/site/operation、exact collector/target、exec/obs scope、真实路径 locator、长度和 SHA-256、表示层、原封存字节 | 先封存可得原证据，hash 文件对应真实 receipt；Raw 失败不能伪造成功 Facts/Current，已封存而解析失败保留诊断/历史；已解码命令文本不是网络传输字节 | 历史 G0 可做 parser/字节来源；无真实 AC 必需命令、光衰及 Radio/WLAN 原始返回 |
| History/Facts | site + immutable task/ordinal/event key；collector AC、typed AP subject 可空（UNKNOWN 时 reason 必有）、原 assignment、source/generation、receipt、时间/状态 | 原归属可回放；旧/current owner 不改写历史；同 receipt/事实幂等重投影不重建 AP/重复事实；拒绝缺证据、错误 scope、重复 ordinal；旧结果不晋升 Current | D18 已证部分关系/UNKNOWN 语义；无新 Schema 真实 History 冷读 |
| SITE_SCOPE SYSLOG | site run/session/stream/source scope；设备目标/地址不适用项 NULL | 五项空目标合法，不以0或虚构实体填充；事件有已证设备才落相应 typed subject；不从目标 NULL 判孤儿 | D17 勘误及 D22 合成 SITE 测试，当前候选尚未运行 |

动态投影与历史读取必须保留捕获时真实 AC/subject 及来源从属；历史旧归属不需要与最新 AC 相等。活跃 Task 和 Current 必须检查当前已核证归属。SQLite 物理文件间不能用普通 FK 实现跨文件引用；每个本库 FK/PK/CHECK + 跨库应用检查、现有持久化/事务恢复边界的定向测试缺一不可。不能以 fixture 的 Python helper 代替正式 writer/owner 验收。

## 3. 候选后执行核对矩阵（全部 NEW CANDIDATE NOT RUN）

| ID | 操作/断言 | 必须留下的结果 |
|---|---|---|
| F01 | 以获授权精确 SHA 正式初始化/API 写入独立测试根；真实匿名拓扑通过候选入口装入 | 两站各自117/683、76/950（含3 AC各）；逐边 exact；不混站，不把试验 ID 当生产 ID；记录 schema_version、实际入口/命令、原/目标/manifest hash |
| F02 | 同数字两个实体、裸 ID、错 type、错站、wrong owner、退役目标 | 各正确类型可定位不同本体，越界拒绝且相关表行数/内容全不变 |
| F03 | ordinary CRUD/batch/import/retire 发送 AP typed target；AP 删除/退役目标含 AC 数字 | API typed boundary 明确拒绝跨域；两侧业务记录、父及历史证据不误删；AC retire 能识别子 AP 并按核准策略处理 |
| F04 | 有效 AC inventory、空合法结果、缺项/失败/截断/未决 | 一个实际 AC 执行任务，逐 AP 观察，Raw first；无证据不造 AP/Radio；合法空与失败可区分，不将未决晋升或自动删实体 |
| F05 | AP optical/online/Radio/WLAN 的真实捕获、错误父、错来源/代次/字段 | exact typed subject + receipt + 原观察关系，错误和过期保持原有效 Current；没有真实返回就记录 NOT VERIFIED，不能以合成通过抵扣 |
| F06 | 任务、receipt、raw locator、hash、Facts、Current、History 串接及重复投影 | 跨文件对账逐条，证据不存在/错摘要拒绝，计数不膨胀；当前值从确切已确认事实恢复；站点 SYSLOG 空目标合法 |
| F07 | 关闭所有写者、完整复制或原新根冷读、重启核验 | 候选真实新进程通过批准的入口冷读，4库 integrity/FK、引用及 Raw 原字节对账；仅只读脚本通过属于冷读核验工具，不能声称 Product |
| F08 | 正式任务启动、取消、停止排空、重启、异常保障 | 由 ROG 在隔离 VLAB 实际运行；保留任务状态、实际进程、Raw/History、重试与资源退出证据；不在原数据库强退注入 |

## 4. 状态层次

DATA_ADAPTATION：D22 旧原型真实分类/归属 PASS；D23 对正式候选尚未运行。ISOLATED_DATABASE：D22 静态原型通过；最新候选 WAIT_SCHEMA_CANDIDATE。FOUR_STORE_CONTRACT：历史合成 44/44 PASS 只在原 fixture，候选未接管。PRODUCT_PERSISTENCE / WINDOWS_PRODUCT / FIELD_VERIFICATION：NOT VERIFIED；不得互相替代。D23 准备完毕不改变任何层级。实际候选出现后依本报告、D23 冷读/适配准备和 ROG 清单，固化输入/输出 SHA，逐项新证据，不重复旧测试。
