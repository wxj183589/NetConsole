# D23｜真实数据适配准备（非正式 Schema 写入）

**DATA_ADAPTATION 输入准备 PASS；实际候选入库 WAIT_SCHEMA_CANDIDATE / BLOCKED。**

## 1. 唯一输入来源

本轮不扫描原始现场资产、不访问旧 V1 / V2 正式库、不重复 D22 的两站新库建模和 44 项合成四库测试。只读已存在的 D22 脱敏 Static 原型，其中的设备号和 label 已是 D22 匿名试验映射，不是原始真实 ID 或名称。

| 输入 | 既有 SHA-256 | 核验 |
|---|---|---|
| D22 site-1-static.sqlite3 | a7fa3296e93e3ef772b4ebe7d1e998297dc7901b67fbb2b2620447e6233109b2 | 输入前后相同 |
| D22 site-2-static.sqlite3 | 7988ebfb421539abfa1202042d96b99cc799267f417b1efe2ff728030b92ed26 | 输入前后相同 |
| D17 既有杭9 隔离源（本轮不再读取） | 4e87a8aa2979cc97ff254664c7f1293ee3074e9925480ca3d1605cf91ec5f8e3 | 沿用 D22/D17 证据 |
| D17 既有杭10 隔离源（本轮不再读取） | 831d21665e1f4dc89d9edbad4b261afc688ba1a6804747008f78259d70afef18 | 沿用 D22/D17 证据 |

D22 固定 `49eaf964be63fcf5d14dbf27a6e9b3a346222147` 的 D22_NEW_SCHEMA_ADAPTATION.md；D17 固定 `d86cf8040734bf9f3c228eec638491f8c60eccb3:dot/reports/fifth-phase/d17/D17-READONLY-EVIDENCE.json` SHA-256 `77e7cb201c04c6b498cc315f6be64d1b6e0c4407173e0eb073ed95ff915c58ba`。未修改这些证据。

## 2. 实际可重复适配准备

脚本 [D23_prepare_adaptation.py](D23_prepare_adaptation.py) 仅使用 Python sqlite3 与 hashlib。读取前严格校验 D22 源文件 SHA-256、无 sidecars、路径/别名边界；以 `mode=ro&immutable=1`、`PRAGMA query_only=ON` 读取既有脱敏原型的 `fixture_site,devices,fit_ap_devices` 最小字段。输出本机独立 D23 VLAB `D23_prepared_topology.json`，以稳定站点、ID 顺序及规范 JSON 确定性生成。保留 D22 fixture hash、D17 原隔离源摘要、D22/D17 Git commit。

实际执行两次，分别输出到 D23 独立目录及其 repeat-check 子目录，字节完全一致（SHA-256 **a9230c014e48469932ad26f1ce48804dd7d92b5f0515d6c341f5365176557b07**）。第三次尝试相同输出路径被拒绝（exit 1，不覆盖）；无完整候选 SHA 拒绝比对；尝试正式根作为输入，在任何 SQLite 读取前即拒绝。没有访问正式根实际内容。源两个 fixture hash 再次一致。

| 预备数据分类 | 杭9 (site 1) | 杭10 (site 2) |
|---|---:|---:|
| DEVICE | 117 | 76 |
| 其中 AC | 3 | 3 |
| FIT_AP | 683 | 950 |
| AC/AP 归属 | 683 | 950 |
| 包含零子 AC 的子数分布 | 0/189/494 | 0/0/950 |
| 原型中的类型化数字重号 | 117 | 76 |

合计 193+1633 = 1826 条**脱敏数据输入条目**、1633 归属关系，来自 D22 已适配的结构；本轮是将其打包为可重复输入，不声称再次执行真实数据入库和四库验证。普通设备、FIT_AP 用各自独立逻辑 ref，AP 通过 `ac_device_ref` 关联普通 AC，不能从裸数猜测实体域。输入数据只保留 kind、匿名 label、原型退休状态与父链。没有原始 IP、MAC、名称、凭据、设备日志或实测值。

### 命令（已实际执行）

```powershell
py -3.13 -B D23_prepare_adaptation.py prepare --input-dir "D:\NetConsoleData-vlab\evidence\dot-d22-20261231\static-adaptation-private" --output-dir "D:\NetConsoleData-vlab\evidence\dot-d23-20270101"
```

已存在输出时不覆盖；复跑需先新建该 D23 evidence 下独立子目录，再指定其为 output-dir。脚本不执行建库 DDL、不写 SQLite、不运行 Product。准备包留本地，Git 只保存脚本和脱敏摘要，不提交结构明细或 DB。

### 正式候选获得后的适配契约（未执行）

ROG 提供 exact 40 字符候选及正式初始化、Repository/API/DDL 字段契约。先审查新根仅在隔离 VLAB、无生产写入；由该候选的正式加载和读回入口构造实际实体，记录输入 ref → 候选实际整数 ID 映射，并从实际读回导出 `D23_CANDIDATE_EXPORT_V1`（不猜测候选 SQL）。最小 export 字段为：

- `format`、`candidate_sha`、`input_sha256`，两站 `sites`；
- 每站 `site_id`、`devices[]`：device_ref、device_id、kind、retired；
- `fit_ap_devices[]`：fit_ap_ref、fit_ap_id、ac_id（实际候选 AC 的普通设备 ID）、retired。

`D23_prepare_adaptation.py verify-export --prepared ... --export ... --candidate-sha <exact>` 比较冻结输入 hash、两独立站点、每一行域内数量、重复 ref/域内 ID、正整数、kind、retired、精确父关系；允许 device_id 与 fit_ap_id 同数字。实际 export 文件应处于 D23 隔离证据目录，必须源自真正候选库/Repository；本身 JSON 通过不证明物理 DB 持久化，因此须另外运行 cold read 和候选产品测试。当前无正式候选/实际 export，**正向候选比对未执行**，不得填造候选导出。

## 3. 光衰与子资源核验准备

| 资产 | 当前可验证 | 未来候选的实测要求 | 状态 |
|---|---|---|---|
| 1633 AP 归属 | AP/AC 的真实结构匿名映射 | 两表独立实体、AC subtype 与父链逐条读回 | 数据输入 PASS、候选待 |
| 光衰 | D22 四库合成类型引用已有证据，不重复 | 实际 FIT_AP subject、捕获时 AC owner、来源/任务/receipt、真实 measurement/时间；无数据保持空 | NOT VERIFIED |
| Radio/WLAN | 已有合成父链用例 | 真实 AP→Radio→WLAN 的权威实际来源；正确 parent 和 Current/History | NOT VERIFIED |
| 最新 IP | 不作身份，不补造 D17/D22 无证据值 | dis wlan ap all 最新真实观测及其时间/来源；不做 DHCP 周期 | NOT VERIFIED |
| Tasks/Raw/Facts/History | D22 合成结果可作验收断言 | 正式 candidate 的真实 actor/subject 与 typed site/domain/id、receipt/readback | NOT VERIFIED |

D23-03 以及实际四库和冷读仍待候选，报告中的准备包不是 Product 数据、更不是 G2。当前无新的现场可核证样本。

脚本定稿 SHA-256（UTF-8 LF）：`55aac97e82bd383563f15b18e01419a38623ea269dac1c5f1b930aead01ffe8d`；本轮实际准备包原始 SHA 已在上文列明，随同本地证据保留。
