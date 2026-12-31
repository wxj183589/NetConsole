# D23｜新 Schema 真实数据适配准备及增量核证

**准备工作 READY / PASS；正式 Schema 候选 WAIT_SCHEMA_CANDIDATE；实际候选适配、Product、Windows、现场均 NOT VERIFIED。**

## 1. 基线与裁决

GitHub 正式 nc-v2 实际读取 `b79cd3d007f6d615e7b3121d18fc2a1e10bfac16`，D22 已交付 `49eaf964be63fcf5d14dbf27a6e9b3a346222147`、W329 `178f9914207b1a723ffeea1203a9143502e9f398` 均固定。源代码实际仍为 `devices.kind='fit_ap'` 与 `fit_ap_ac`，没有独立 fit_ap_devices 生产 DDL、正式 Repository 分离、子资源/四库和新库初始化闭环。W329 的影响与测试清单不能代替生产实现。依据详见 [候选核证报告](D23_SCHEMA_CANDIDATE_REVIEW.md)。

维持用户最终简化架构：普通 devices 与 fit_ap_devices 各自整数 PK，允许不同实体同数字；跨域必须带站点及实体类型、父 AC、任务/观察证据。AC 是普通设备和管理执行主体；AP 是独立观测对象；Radio/WLAN 明确父链。无复杂全局签发、DHCP 地址周期、V1 历史迁移。本轮无授权自行创建正式 Schema，故 **WAIT_SCHEMA_CANDIDATE**。

## 2. D23 实际新增资产

不是重做 D22。D22 已验证 1826 条结构及 1633 归属、16 负例、独立四库合成 44/44，本轮仅承接已核证脱敏 SQLite 原型，绝不复扫原始资产、重建正式库或重复 D22 测试。

- 只读提取 D22 既有匿名试验编号和分类/关系，生成新 D23 确定性输入包：两站设备普通 117/76、FIT-AP 683/950，合计 1826 个条目、1633 条 AC 归属。保留 D17 原隔离源和 D22 新原型 SHA，真实光衰/Radio/WLAN/最新 IP/任务历史缺失处记 NOT VERIFIED。
- 准备包实际独立生成两次、字节完全一致：`a9230c014e48469932ad26f1ce48804dd7d92b5f0515d6c341f5365176557b07`。重复覆盖、正式目录作为输入、缺完整候选SHA 3项拒绝通过。没有执行实际候选写入。
- [D23_prepare_adaptation.py](D23_prepare_adaptation.py) 可重复准备输入、验收候选 canonical export 的域内身份/父关系及 SHA 绑定；真实候选 export 正向校验未执行（等待正式候选和 Repository 实际读回）。
- [D23_cold_read.py](D23_cold_read.py) 只对明确候选 SHA 绑定的既有隔离四库、显式字段与跨库映射进行只读检查，禁止原始资产、生产根、路径别名和 sidecars；已运行 3 项预检拒绝测试，未执行候选实际冷读。
- 四库、光衰、Radio/WLAN、Golden 接入及 ROG 执行核验清单全部准备；没有创造任何新真实数据或 G2。G0 19、G1 21、G2 0；现有 Parser/G1证据不等于新 Schema Product。

所有 SQLite、脱敏结构明细准备包和原始证据留在 ROG 本机既有授权 VLAB。Git 只提交7份 Markdown、两个只读/脱敏准备脚本及 SHA256 清单。

## 3. 验收层级（不合并计数）

| D23 层级 | 本轮实际状态 | 原因 |
|---|---|---|
| DATA_ADAPTATION | PASS（输入准备）；实际候选写入 BLOCKED | 两站可重复包；无正式 Schema |
| ISOLATED_DATABASE | WAIT_SCHEMA_CANDIDATE / NOT VERIFIED | 不能用 D22 独立原型替代 ROG正式候选 |
| FOUR_STORE_CONTRACT | READY_CHECKLIST；正式候选 NOT VERIFIED | D22 44/44 是历史合成资产，非本轮执行 |
| PRODUCT_PERSISTENCE | NOT VERIFIED | 无实际正式 owner/runtime/Raw/Facts/Current/History |
| WINDOWS_PRODUCT | NOT VERIFIED | 无 Windows Product 实际运行、关闭重启 |
| FIELD_VERIFICATION | NOT VERIFIED | 无实际现场采集/真实光衰/Radio/WLAN |

D23-03/04 实施前必须取得精确候选 SHA 和实际安全的 Product/Repository 初始化接口，核实隔离根与正式根隔离、不能自动覆盖原始资料；若缺字段、初始化不完善或引用不明确，分项 BLOCKED/NOT VERIFIED，不自行拼 DDL。候选一旦满足，使用输入包与真实接口加载后收集 export 和冷读证据；独立验证与 Product 运行证据严格分层。

## 4. 交付索引

- [候选审查](D23_SCHEMA_CANDIDATE_REVIEW.md)
- [真实数据适配准备](D23_REAL_DATA_ADAPTATION.md)
- [四库核验清单](D23_FOUR_STORE_VALIDATION.md)
- [冷读核验准备](D23_COLD_READ_VALIDATION.md)
- [Golden 覆盖](D23_GOLDEN_COVERAGE.md)
- [ROG 执行清单](D23_ROG_ACCEPTANCE_CHECKLIST.md)
- [SHA256SUMS](SHA256SUMS.txt)

独立分支 `dot/v2-d23-schema-adaptation` 从 D22 证据分支派生。无生产代码、正式数据库或正式分支修改。继续等待 ROG 正式候选，按小时只读核查，不将测试/文档增量误作候选；仅有实际可执行候选或新阻塞时通知。
