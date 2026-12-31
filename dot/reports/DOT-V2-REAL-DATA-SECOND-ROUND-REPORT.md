# NetConsole V2｜第二轮真实数据专项核验

**本轮 20261231-165032；复用首轮20261231-162451资产清单、已提取隔离库及少量目标副本，无全盘复扫。**

## 已完成
- D05：杭10 1,009条，866条设备时间晚于接收，827条>30秒；P50=41.395秒，范围-783.690～42.115秒，1005条历史择接收时钟。两包28/28 Raw SHA与记录数匹配，9693/9693事件原始NDJSON行及接收时点逐条核证。原始文本头无年/时区；V1结构化补出+08:00，不能当设备校准。
- D06：杭9 97、杭10 639变化对，均相同规范MAC与一致非空SN；736个来源内不同AP历史引用。95/621个IP跨不同MAC只是前/后观察复用候选，按明确changed_at当前状态尚不能核实复用时序，不判冲突/换机。
- D07：两包在线141,743条身份均unresolved，entity/Radio/section缺失，train_id缺134,581条；station非空不证实历史位置。在线别的父键、行数闭合。离线24个每文件库、23个source_files、1,166,337个mesh_links；杭10 13 partial、1 unreadable，76个switch_events源键空。

## 高价值 V2 真实业务候选（非已复现缺陷）
1. 双时钟：实际1,009条杭10WMesh，复核正负差、阈值、年份时区、符号、排序与导出；保留证据。
2. Raw和关联：逐条复用校验通过的NDJSON，以ZIP清单SHA或GZIP展开SHA验证；解析异常不能伪装正常；跨文件切换需保留证据。
3. DHCP及AP时点关系：同实体换址、跨设备地址复用候选、缺旧态、换机位置继承；禁止当前IP/MAC关系反向覆盖历史。
4. 车辆质量：明确未知位置、无观测、实际通过、计划范围；不由unresolved推断离线或未经过。

## 交付
- DOT-D05-WMESH-TIME-ANALYSIS.md SHA-256 52583ab0c15d2aaaec39e9842c703806e8a15e956fbda117de08a534fd67e61c
- DOT-D06-FIT-AP-IDENTITY-ANALYSIS.md SHA-256 322e9d76c932820765e24fa996dcfd51c1738615a5571a98d9a3b3b043572751
- DOT-D07-MR-MESH-RELATIONSHIP-ANALYSIS.md SHA-256 6126053506a19055cc3439d07b7e2aee7b5136b322c1328753e31c8cc7000169

ROG独立V2环境未提供，未运行真实重放或四库对账；只写VLAB。四份MD为脱敏中转候选，证据JSON与原始数据全部留本机。

## 可复核证据（本机VLAB，禁止上传原始资产）
- DOT-SECOND-ROUND-EVIDENCE-CORRECTED-20261231-165032.json SHA-256 3fb6f74d1cece38f0b6be63e3289778996933313ec207ed16ea090e2f6dfadf0
- DOT-SECOND-ROUND-RAW-RESOLVED-20261231-165032.json SHA-256 c14c4a56bb69d104207e10f17ca34451bf73a9223cec9360c26705d7ab6616e6
- DOT-SECOND-ROUND-RAW-IP-VERIFY-20261231-165032.json SHA-256 07bc03964339ce94123fa038a4cc8cdf56cc801c907ded56a3eaf159f91fc338
- DOT-SECOND-ROUND-TIME-HEADER-20261231-165032.json SHA-256 e7e962da60358504bf68b242523dfd7ad6c2aa2a82c1ccd4fed5e04cf3215c64
- DOT-SECOND-ROUND-CLOCK-SIGN-20261231-165032.json SHA-256 7ad9e8a7288f53b16407337d3e9efa3b7e9dcfc602845dc881444695e5119ad4

所有源保持只读；仅聚合、字段结构、匿名记录哈希。尚未执行V2重放/四库验收。
