# D22｜FIT-AP 独立分表真实数据核证总报告

日期：2026-12-31 UTC+08。**隔离适配 PASS，实际 Product NOT VERIFIED。** 本轮不是生产实施，不部署、不迁移、不操作正式数据根。

## 一、固定基准与架构裁决

实际 GitHub nc-v2 首次读取：`4bde678191d2451ed9ec055d6448d7e710719b84`。D21 交付基线 `8e1fba87491efd8f8f55ffcce0c62656b03fac02` 仅为独立报告证据。当前正式代码仍是混合设备模型（`src/netconsole/repositories/v2_integer_foundation.py:1375–1398`），B215/B216/B217 为旧候选设计。

**以用户本轮最终简化方案为准，替代 D20/D21 原来的单资源签发登记建议：**

- 普通设备 `devices`，FIT-AP 专有 `fit_ap_devices`，各自独立整数主键。在同一局点，两表相同数字完全合法，不能混为同一对象。
- AC 保持普通设备身份及 FIT-AP 管理权；AP 自己的业务实体、父 AC 关系和 Radio/WLAN 子资源；普通设备 CRUD 不操作 AP。
- 跨表或跨库的通用业务目标必须带 `site_id + entity_kind + entity_id`，并验证业务允许的类型、父 AC、相关任务及证据；仅在字段本身明确限定类型/站点时可使用普通整数外键。不从 IP、MAC、名称、序列号或裸数字推断身份。
- 每次实际 AC 采集 `dis wlan ap all` 获取最新 IP，保存为有效观察属性；不存在即 UNKNOWN，不作身份证明，不建立 DHCP 历史周期。
- 不引入独立 registry/CONTROL/HEAD/anchor/复杂签发方案，不迁移旧 V1/V2 历史。新 schema 与新数据库正式初始化由 ROG 负责，本轮只验证独立实验副本。

现有主线中的 `fit_ap_ac CHECK(fit_ap_id<>ac_id)`、光衰请求同号拒绝等旧混合域条件，未来独立编号下须按类型校验替换，不能因此禁止合法同号。此为待实施契约差异，不代表当前 Product 已修改。

## 二、新增实际证据（不是重复历史统计）

D22 新建两份 SQLite Static 原型，从 D17 **之前就已隔离、已核证**的两站 Static 只读副本作最小匿名投影，严格核实源哈希，读取分类、退役和 AC/AP 整数关系，不输出原始 ID、不读设备名称文本/IP/MAC/凭据/Raw；两站映射到各自新域编号。结果：

| 指标 | 杭9 | 杭10 | 合计 |
|---|---:|---:|---:|
| 普通设备 | 117 | 76 | 193 |
| FIT-AP | 683 | 950 | 1633 |
| AC（普通中） | 3 | 3 | 6 |
| 新表真实关系 exact | 683/683 | 950/950 | 1633/1633 |
| AC 子数分布（含零） | 0/189/494 | 0/0/950 | 分站保存 |
| 故意允许数字重号、typed 解析 | 117/117 | 76/76 | 193/193 |
| 错类型/局点和 SQL 负例 | 8/8 | 8/8 | 16/16 |
| integrity / FK | ok / 0 | ok / 0 | PASS |

两个新原型关闭后分别以独立只读连接冷读 1633/1633 原边 exact。两个源副本 SHA 前/后一致。结构数据 1826/1826 容纳成功；不能等同生产设备档案全字段导入。原型映射、SQLite 文件及脚本本地私有保留，不上传真实数据/数据库。

### 四库合成契约实际执行

在与上述真实结构原型**独立**的 VLAB 新目录创建 Static、Dynamic、Tasks、History 四份小型 SQLite（明确 TEST_ONLY）。故意 AC=1/AP=1，实际执行 **44/44**（15 项正向含计数与冷读，29 项反向拒绝）。核验：
- AC collector 与 AP subject、site/domain/id、执行来源与观察来源、当前父 AC 和历史原归属。
- AP optics/online/Radio/WLAN Current 及严格父链引用；未知观测不得变成 confirmed Current；IP 仅观察值、不增加身份。
- 3 Tasks、3合成 Raw receipts、4 Facts、4 Current；错误 hash/类型/父链、重复事实、错误 projection 等全部拒绝。站点级 SYSLOG 合法空 target。
- 新 Python 进程只读冷启，四库 integrity/FK 和 Raw/receipt/Facts/Current 对账通过；7/7 文件 SHA-256 独立再核。合成标记 Raw/测量字段不是现场报文或真实测量，不作为 Golden/G2。跨库引用使用测试级应用校验，不等同生产原子事务或 Product recovery。

## 三、数据适配与 UNKNOWN

- 现有站点实际同 AC 名称重复组为0，但不是物理去重；不能用 IP/MAC/SN/名称全局合并。9001 缺真实 AC 父及 profile，保留未知，不强迫插入、不删除其历史。
- 1633 AP 无已核证普通管理地址、source binding、组织/区段；第一轮身份/AC 归属允许落地，缺项如实显示。两线旧数据不能提供真实光衰、Radio/WLAN 实测和正式 Raw/History 闭环；新原型对应真实 Radio/WLAN 行留空。
- D18 未决/多义/历史匹配不等于已核证实体，无真实事件归属、拓扑、Radio 证据就 UNKNOWN。保持原 peer/local 语义，不能套入新主键猜测。
- Golden 仍为 G0=19、G1=21、G2=0，复用 D21 已核实 manifest/字节和 7 份主线 fixture，不重复 D13/D19。可用于 parser、正反关系和四库验收设计；AC 原始命令、真实光衰、真实 Radio/WLAN、RFC5424、Product 停止/重启/恢复等待 ROG。

## 四、交付状态

| 专项 | 状态 |
|---|---|
| D22-01 真实数据清点及 AC 关系 | PASS（结构）；PARTIAL（属性/历史/重复物理身份） |
| D22-02 新模型适配 | PASS（实际两站隔离 Static，不改正式表） |
| D22-03 四库引用 | PASS（明确合成隔离契约）；Product NOT VERIFIED |
| D22-04 Golden | PASS（覆盖矩阵）；PARTIAL（现场样本） |
| D22-05 正式新模型及运行 | NOT VERIFIED，等待 ROG 实施及真实 Product |

P0 实施工作：按独立域 DDL 整理旧消费者；明确类型化目标与 AC collector/AP subject；实现实时采集到 Raw、Facts、Current、History 的原生闭环，实际 Windows Product 操作及冷读验证。不是复杂签发/多机架构或缺失属性全量补齐。

## 五、成果目录

- [真实数据清点](D22_REAL_DATA_INVENTORY.md)
- [FIT-AP AC 归属映射](D22_FIT_AP_AC_MAPPING.md)
- [实际隔离 Static 适配](D22_NEW_SCHEMA_ADAPTATION.md)
- [实际隔离四库验证](D22_FOUR_STORE_VALIDATION.md)
- [Golden 覆盖](D22_GOLDEN_COVERAGE.md)
- [ROG 量化验收清单](D22_ROG_ACCEPTANCE_CHECKLIST.md)
- [完整 SHA-256](SHA256SUMS.txt)

独立分支 dot/v2-d22-fit-ap-data-validation 从 D21 报告工作区派生；不合 nc-v2。不上传原始/新 SQLite、现场日志或实际 Raw，仅提交报告及 SHA-256。未执行生产采集、重建正式数据根或修改源资产。

## 六、交付收口时的主线增量复核

推送后再次读回 GitHub，实际 nc-v2 变为 b79cd3d007f6d615e7b3121d18fc2a1e10bfac16。相较首次 4bde678191d2451ed9ec055d6448d7e710719b84，只新增该一提交（test: cover concurrent exact AC stop and recovery），仅修改 tests/test_v2_product_runtime_ac_resources.py（+68/-10）；Git blob SHA-256 e65a0a327c0c9ae89bc8e553ec0c13cb7cdb6505cf5667b76212aff18daa0654。已核对并发 exact stop 与 close index recovery 的测试资产；本轮未执行业务测试，生产代码、正式 Schema、真实数据适配前提均无变化，前述隔离验证结论原样成立。
