# D23-01 / D23-03｜正式候选库隔离冷读准备

- 状态：**WAIT_SCHEMA_CANDIDATE**。本轮没有新的候选库可执行实际读回；脚本准备完成，拒绝条件已实际运行。
- 获取正式候选完整 SHA、候选实际 DDL/数据根初始化说明、四库字段和引用映射后，方可执行下列流程。脚本不认定任何主线提交天然提供新 Schema，也不生成数据库或者新 Schema。
- 本轮未连接正式数据库、未重新打开 D22 隔离 SQLite、未读取现场 data/Raw、未运行原 Product。

## 已有 D22 证据（仅引用）

固定独立成果 `49eaf964be63fcf5d14dbf27a6e9b3a346222147`。此前真实结构匿名投影的两个隔离 Static 已冷读每条 AC/AP 边一致（683/683、950/950）；D22 四库独立合成契约 44/44 为合成证据（15 正向、29 负例），曾新 Python 进程 mode=ro 复核四库及字节摘要。这不是新候选库验收，本轮不重跑。

| 站点 | 普通设备 / FIT-AP | AC/AP 归属边 | D22 隔离 Static SHA-256（既有结果） |
|---|---:|---:|---|
| 杭9 | 117 / 683 | 683 | a7fa3296e93e3ef772b4ebe7d1e998297dc7901b67fbb2b2620447e6233109b2 |
| 杭10 | 76 / 950 | 950 | 7988ebfb421539abfa1202042d96b99cc799267f417b1efe2ff728030b92ed26 |

来源：D22 隔离适配结果元数据 `D22-static-adaptation-results.local.json` 与已提交的 `D22_FOUR_STORE_VALIDATION.md`。仅复用之前核证的摘要及数量，不重扫旧数据库、原始现场数据或扩大 Golden。

## 可重复运行的冷读工具

`D23_cold_read.py` 是独立 Windows Python 脚本，SHA-256：

`de41f08bf24836cd621d2395e396566e7d695c46e29951a63ffb5be0e3fe56f5`

执行边界：

1. 仅接受 `D:\NetConsoleData-vlab\evidence\dot-d23-20270101\candidate-isolated\candidate-<完整 SHA>\...` 下已存在的独立目录；调用者必须传入完整小写40位 SHA 和已审批实际字段 contract。目录不存在即拒绝，不创建任何文件。禁止读取正式 V1/V2 根、任意未指定目录、父路径穿越、symlink、Windows junction/reparse point、hardlink。
2. Contract 必须位于候选隔离目录内部，以 JSON 文件名显式提供，记录 candidate_sha、scope=D23_ISOLATED、site_id、四库的真实文件名及每库 site provenance (实际 site metadata 所在表/列)。仅接受四个不同的已存在普通 SQLite 文件，既不初始化也不迁移；真实项目没有新 DDL 就不能靠脚本伪造验证。根名称与候选 SHA 匹配仅是防误操作，**实际构建来源仍由 ROG 证明**。
3. 每个 DB 拒绝有 `-wal`、`-shm`、`-journal` 边车。ROG 必须先完成正式候选隔离运行中的停止、排空、checkpoint、关闭及独占写者确认；本工具不能替代关闭证明。只读取静止且已关闭的独立文件；用 `mode=ro&immutable=1`、query_only、trusted_schema=OFF，表/字段只接受严格 SQL identifier，禁止 virtual tables，进程关闭连接后再次逐文件哈希及文件身份/大小/mtime 核对（并检查是否出现边车）。哈希核对全文件字节但不输出任何业务原字段值；元数据列名单不允许原始数据、用户名、密码、地址文本、MAC/名字等敏感列。
4. 候选 contract 显式给出每个表的列名、声明类型、唯一 key、expected_count；verify 模式还必需独立记录的 expected_sha256。脚本检查 SQLite integrity、FK、列存在及声明类型、key 非空/唯一、行数、选定列的规范有类型字节哈希，以及每库 site provenance 恰为当前 site。跨库不能靠 SQLite FK 自动保证，因此由 contract 显式声明对应表/类型限定条件/元组列/NULL策略/期待计数，检查每个非空引用恰命中一条候选目标记录。空引用只能按显式约定且整元组为空；site-scope/UNKNOWN 的可空 id 列应单独检查（site 已由 site_check 证明），不可把半空值当作已确认实体。空来源的引用检查标记 NOT_EXERCISED。
5. `snapshot` 模式用于首次读取已关闭的隔离候选数据库，输出仅行数、hash、声明引用计数，不是冷读 PASS；ROG 可独立记录并核对同一套约定字段的业务预期。然后第二个新进程 `verify` 模式对比独立预期摘要。**若只有 snapshot 与 verify 同一静止文件的读回，只能证明隔离文件稳定一致，不能代替 Product 关闭前实际逻辑快照证据。** 若 ROG 在停机前建立经过核证的逻辑快照，可采用同一规范化摘要比较，避免把 WAL 变化当作业务错误。

每个候选站点独立运行（不合并杭9/10）。命令形状（占位符必须替换，不是当前候选）：

```powershell
py -3.13 -B .\D23_cold_read.py --candidate-sha <40hex> --root <实际隔离站点目录绝对路径> --contract <ROG映射文件名.json> --mode snapshot
# 由 ROG 记录/核对逻辑预期摘要后，新进程重新读取
py -3.13 -B .\D23_cold_read.py --candidate-sha <40hex> --root <同一隔离站点目录绝对路径> --contract <带预期摘要的映射文件名.json> --mode verify
```

### JSON 合同格式（仅字段形状，不提供假候选 DDL 或默认值）

- 根对象 `candidate_sha`（完整 SHA）、`scope`（固定 D23_ISOLATED）、`site_id`（正整数）、`stores`（static/dynamic/tasks/history四项）、`references`（命名引用映射）。
- 每个 stores 成员 `file`（已存在 SQLite 文件 basename）、`tables`（实际 table 名→table spec）、`site_check`（endpoint，store 由当前库填充；columns 必须明确提取 site_id，且唯一匹配），禁止任意 SQL。
- table spec：`columns`（实际允许读取的元数据列，顺序固定）、`declared_types`（每列实际声明 SQLite 类型）、`keys`（columns 子集）、`expected_count`（非负，可0）、`expected_sha256`（verify 必填的64位十六进制摘要，由独立批准的预期记录提供）。每表最大50万选定行；超限先按候选约定调整测试范围，不默默截断。
- references 的每项：`from`、`to`（endpoint：store、table、columns、可选 where=实际限定列到标量等值或 null，不能包含 SQL）、`allow_null`（布尔）、`expected_source_rows`、`expected_null_rows`、`expected_linked_rows`（均非负整数）。至少明确 AP 专项父归属 `ap_owner`，Static 必须包含两个实体表，并由实际业务映射核对 AC 管理角色；各跨域引用应明确实体类型、site、owner、source/generation 等，不允许仅靠裸整数猜测。该 JSON 需由 ROG 对照实际候选字段签收，本工具不会自行认定字段、猜测 Schema 或声称声明映射覆盖全部业务。
- 摘要协议：sha256 输入为紧凑 JSON 的 columns 数组+LF，再按完整 canonical row 字节排序，每行+LF。每单元按 sqlite 返回值编码为 `["null",null]` / `["int",n]` / `["float",float.hex()]` / `["text",s]` / `["blob",bytes.hex()]`。JSON ensure_ascii=True、分隔符紧凑；比较实际值类型，避免整数/字符串等误同一。脚本仅输出摘要与计数，不输出所读行。

## 本轮实际执行的安全自检

| 用例 | 实际结果 |
|---|---|
| 非40位 SHA + 正式 V2 目录参数 | 退出码2，拒绝完整 SHA 不符合要求；未触及任何数据库 |
| 完整 SHA + 正式 V2 目录参数 | 退出码2，拒绝超出 D23 指定隔离范围；在路径 lexical gate 即拒，不打开目录/文件 |
| 完整 SHA + 不存在的 D23 候选隔离目录 | 退出码2，FileNotFoundError，无创建动作 |

以上只是路径/输入拒绝测试，没有任何实际 candidate SQLite、没有测试夹具或原数据读写。获得实际 Schema 后再执行核证正例/负例及产品停止后的隔离读回。

## 验收等级

- DATA_ADAPTATION：D22 旧匿名结构 PASS 只作输入；D23 新候选仍 WAIT_SCHEMA_CANDIDATE。
- ISOLATED_DATABASE、FOUR_STORE_CONTRACT：D23 尚未运行，NOT VERIFIED；脚本未来 PASS 仅声明的隔离映射、计数、引用及字节读回。
- PRODUCT_PERSISTENCE / WINDOWS_PRODUCT / FIELD_VERIFICATION：NOT VERIFIED。不得依据冷读脚本 PASS 提升。特别是缺真实光衰、AC 原命令 Raw 和 Radio/WLAN 实测输入，均继续 NOT VERIFIED。G0 19/G1 21/G2 0 不变。
