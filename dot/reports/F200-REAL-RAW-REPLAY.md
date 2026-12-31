# F200 Real Raw Replay

核验日期：2026-12-31（UTC+08:00）  
状态：**PARTIAL；真实全量 BLOCKED/NOT_VERIFIED**

## 已完成的修复与可复现实验

修复提交：`e8378e66566abdcaca2de1d9ecd2c4fd8a14e774`。

H3C RFC3164 样本：

```text
<189>Dec 21 17:18:50 2026 DOT-HOST %%10WMESH/5/MESH_LINKUP: ready
```

当前 parser 结果：

| 字段 | 结果 |
|---|---|
| `format` | `rfc3164` |
| `timestamp` | `Dec 21 17:18:50 2026` |
| `hostname` | `DOT-HOST` |
| `app_name` | `%%10WMESH/5/MESH_LINKUP` |
| `message` | `ready` |
| Raw | 原始字符串保持不变 |

另行确认：普通 RFC3164 数字 hostname `1234` 仍保持 `hostname=1234`、`app_name=APP`；旧 parser projection 仍能从 pre-year 形式得到旧 Facts 字段；`_verified_parser_projection` 返回包含年份的当前 timestamp。相关自动化测试已执行，不把 parser 通过扩大为真实 Product/现场通过。

## 既有 VLAB 证据

本轮只读取既有脱敏/隔离证据，不扫描 `E:/1`，不复制、迁移、上传原始数据库、Raw 或日志，不改写 `D:/NetConsoleData-dev-v2`。

- 第三阶段 manifest：`cd515052b546225fee4362e88f925c78c33d5be9`，manifest SHA-256：`0e0f03eb8fc09631ef592e8e585dbdc79210234d64990c9e2cbf642125b45cfc`。
- 既有报告保留 20 份脱敏样本，G0/G1 资产可追溯；不含完整 9,693 条原始 Raw。
- 第四阶段 D16：20 个不可变脱敏样本，14/14 专用字段与 Expected 一致，14/14 复现旧 hostname/年份缺陷；这是修复前/待修复证据，不是修复后验收。
- 第三阶段基线记录：9,693 条真实报文的通用头部字段为 9,693/9,693 失败，专用事件类型为 9,693/9,693 与 V1 一致；该记录没有当前修复 SHA 的全量复测结果。
- 第四阶段总体：G0=14、G1=6、G2=0；不能将 G0/G1 子集改写为 9,693/9,693 或 Product 四库通过。

## 9,693 全量状态

**BLOCKED/NOT_VERIFIED**。当前 VLAB evidence 目录没有可直接读取的完整原始输入与逐行 SHA 对账物；原始 `E:/1` 又被明确排除在本轮操作范围之外。缺少以下证据时不产生 Expected 数字，也不填充虚假的 PASS：

1. 固定修复 SHA 与完整 NDJSON/Raw 输入 manifest。
2. 9,693 条输入逐条 SHA、数量、顺序和 Raw receipt 对账。
3. parser 后 `hostname`、年份、`reported_time_text`、专用事件字段及异常分类。
4. Raw → Facts → Current/History 的 Product 运行输出与 readback。

## 可重跑命令

在取得批准的隔离 Raw manifest 后，先验证 parser/冷读契约：

```powershell
$py = 'C:\Users\18358\AppData\Local\Programs\Python\Python313\python.exe'
$env:PYTHONPATH = 'src'
& $py -m pytest -q `
  tests/test_local_network_services.py::test_h3c_year_header_preserves_published_g0_metadata_and_raw `
  tests/test_v2_h3c_syslog_upgrade.py `
  tests/test_v2_h3c_syslog_page_upgrade.py `
  tests/test_v2_h3c_formal_transfer_upgrade.py
```

全量复测必须在隔离目录中固定输入 manifest 和当前修复 SHA 后，由具备 Raw 读取权限的 VLAB runner 执行；本轮不自行猜测输入路径或扫描现场盘。

## 时间语义

H3C 头部年份只补全 RFC3164 的设备时间文本。它不等于接收时间，也不产生不存在的时区 offset；`received_at` 必须来自 Raw receipt，`event_time` 只有在业务证据明确时才可发布。当前真实 Raw/Facts/History 逐行闭环仍 **NOT_VERIFIED**。

