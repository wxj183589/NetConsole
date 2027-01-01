# D29｜FIT-AP 实际分表候选的真实脱敏拓扑适配及冷读
执行：2027-01-01，ROG 原生 Windows，Python 3.13 / SQLite 3.50.4，Dot 独立工作树；未运行生产采集、未写正式数据库、未使用 NC-LowIO VM。
正式主线对照：d6042340c5e1164765ee2ff3b2db423ce50831e4。
固定候选：4c7118075be278383bf4151310f551c70549f787（verification/lane-a174-split-first-run-owned-parents；包含 4abf8b0 分表及读 API，再增加测试父目录所有权修正，未合入 nc-v2）。
真实脱敏输入：D23_prepared_topology.json，SHA256 a9230c014e48469932ad26f1ce48804dd7d92b5f0515d6c341f5365176557b07。D23 工具固定 a3af64c987f07492dbf06881fe9121d77da8a443。输入源字节未变。输入 ref 是现有匿名局点内整数，不是生产 ID。没有重扫原始数据。
## 结果
| 数据适配 | 杭9 | 杭10 | 合计 |
|---|---:|---:|---:|
| 普通设备 |117|76|193|
| 独立 FIT-AP |683|950|1633|
| 实际 AC 归属 |683|950|1633|
| 普通/AP 同数字 ID |117|76|193|
| synthetic Tasks AP subject |683|950|1633|
| synthetic History AP subject |683|950|1633|
| 拒绝错误 entity_kind 的新检查 |4|2|6|
候选实际 native TEST initializer（initialize_fit_ap_split_test_site）、候选自身 canonical snapshot import/export roundtrip、D23 既有 export verifier 验证真实两站输入映射完全一致。四个库共16个闭合拷贝（两站 real topology only + 两站独立 synthetic Task/History contract），分别由独立 Python 子进程 snapshot 与 verify：完整性、外键、明确类型和 row digest 均通过，冷读文件 SHA 不变。两次完整独立执行均 PASS，第二次是加固路径检查后的复验；无覆盖。真实拓扑没有 Tasks/History 字段证据，合成引用完全分离，测试 receipt 不代表真实 Raw。Dynamic optical Current、Radio/WLAN 均为空，标 NOT_EXERCISED。真实业务写入/实际光衰/Radio/WLAN/Raw/Facts/现场数据 Product persistence、Electron、NC-LowIO、G2 均 NOT VERIFIED。
额外复用候选的历史定向测试：独立同号、Radio/WLAN 子资源及父链拒绝、canonical roundtrip、Tasks/History exact session 和原AC保留，共 4/4 PASS，4.62 秒，退出码0；不把合成测试当作现场证据。
## 复现命令
从独立工作树，在原生 Windows 安装候选要求的测试依赖、同机保有未改动的 D23 工作树和私有准备包时：
```powershell
$env:PYTHONPATH = "$PWD\src"
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:GIT_OPTIONAL_LOCKS = '0'
py -3.13 -B dot/reports/d29/D29_fit_ap_candidate_adaptation.py
py -3.13 -m pytest -q -p no:cacheprovider tests/test_v2_fit_ap_static_split.py::test_fit_ap_split_initializes_independent_same_number_entities tests/test_v2_fit_ap_static_split.py::test_split_static_snapshot_round_trip_and_preflight_rejection tests/test_v2_fit_ap_static_split.py::test_fit_ap_subject_binds_exact_task_session_and_retains_original_ac
```
工具固定候选基线、源代码/原有测试未改、D23实际 SHA、输入 SHA，只允许候选新建 TEST 根及 D23 独立新目录；拒绝已有输出覆盖；副本与证据均留在本地独立测试/VLAB。GitHub 只推送工具/聚合 hash/报告，不上传 DB、原始或逐条现场资产。
## 阻塞与移交
A 类已解除：真实脱敏拓扑适配工具缺失、实际候选数据规模 roundtrip 与独立冷读证据缺失。目前未能核实用户所述19项的具体编号或负责人与逐项状态：已授权 DSH CLI 之前 RUNTIME_UNREACHABLE，最新实际 E:/AI/codexhost/bin/codexhost.exe 不存在，Get-Command codexhost 无返回，4400 不监听；没有绕过接口、猜测19项或调度他人。B 类待总控接收候选复测/重复任务去重；C 类仍需 E 独占 NC-LowIO 执行真正 Windows backend 测试及 F Electron，Dot未争用；D 类正式 schema、四库真实写路径与产品验收由 ROG 裁决。候选实际分表和只读路径不等于正式 Product 可写配置。下一步：ROG 接入批准的真实采集 writer 后，使用本工具、D23/D27 契约复核实际业务证据，不重复本轮模拟。
