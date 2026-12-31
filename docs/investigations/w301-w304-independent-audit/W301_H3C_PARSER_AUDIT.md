# W301 H3C Parser 独立审计

状态：**PARTIAL**
审计时间：2026-12-31 UTC
审计基线：`9d2b3510358de1e63dd688dca97a763170a42bbb`（`origin/nc-v2`，`fix: recover staged three-source explicit stops`）
审计分支：`cw/w301-w304-independent-audit`

## 1. 审计边界

本报告只审查当前 `nc-v2` 中的 H3C/MR/WMESH 解析逻辑、已有 fixture/test 资产和可复现的静态输入结果。没有修改生产代码，没有修改测试，也没有把源码审查当成 Product、Windows 或真实现场验收。

本轮没有发现可核验的 ROG H3C parser 修复提交或当前主线上的 G0/G1 Golden 运行证据，因此“修复已在正式产品中生效”仍为 **NOT VERIFIED**。

## 2. 代码事实与调用边界

| 能力 | 当前实现 | 结论 |
|---|---|---|
| Active-Link terminal-monitor 解析 | `src/netconsole/services/online_mr_terminal_log_parser.py:34-44,162-202` 的 `ACTIVE_LINK_SWITCH_RE` 只接受行首 `%`、带毫秒的 `HH:MM:SS:fff`、可选年份和固定 `WMESH/5/MESH_ACTIVELINK_SWITCH:` | CODE VERIFIED；输入格式覆盖有限 |
| Active-Link 事件预筛选 | `parse_active_link_switch_logs()` 在正则前用大小写敏感的 `"WMESH/5/MESH_ACTIVELINK_SWITCH" not in line` 过滤 | CODE VERIFIED；与正则的 `IGNORECASE` 不一致 |
| H3C 日期 | `parse_h3c_log_datetime()` 使用日志年份；没有年份时使用调用者 `fallback_year`，再没有则使用当前年份 | CODE VERIFIED；未见跨年/邻近年份策略 |
| WMESH/IFNET/CFGMAN 事件识别 | `src/netconsole/services/local_network_services/wmesh_event_parser.py:7-14,70-78` 使用 `re.IGNORECASE` | CODE VERIFIED；WMESH 事件名识别本身具备大小写兼容 |
| WMESH 设备时间 | `_DEVICE_TIME_RE` 支持可选 `<priority>`、`*%#`、毫秒和年份；`_parse_device_time()` 使用日志年份，否则使用 `receive_time.year`，并沿用 `receive_time.tzinfo` | CODE VERIFIED；没有来源时区或年份回卷判定 |
| 通用 RFC3164 | `src/netconsole/services/local_network_services/protocols.py:237-270` 的 RFC3164 正则只接受 `Mon dd HH:MM:SS`，不接受时间后紧跟四位年份 | CODE VERIFIED；H3C 年份变体存在误分栏风险 |

## 3. 可复现输入结果

以下结果来自当前基线的直接 Python 探针，不依赖 pytest：

### 3.1 年份出现在 RFC3164 时间后

输入：

```text
<189>Dec 17 19:52:55 2026 HZL09-LC38-MR-CT %%10WMESH/5/MESH_ACTIVELINK_SWITCH: Switch an active link ...
```

`parse_syslog_record()` 返回的关键字段为：

```text
format=rfc3164
timestamp=Dec 17 19:52:55
hostname=2026
app_name=HZL09-LC38-MR-CT %%10WMESH/5/MESH_ACTIVELINK_SWITCH
```

也就是说，年份被当成 hostname，真实设备名没有进入 hostname 字段。该结果是当前代码的直接行为，不代表真实设备一定采用这一变体；需要 Golden 样本确认输入格式及 Product 路由是否使用此字段。

### 3.2 Active-Link 输入形态

| 输入 | 当前 `parse_active_link_switch_logs()` |
|---|---|
| `%Jul 3 19:19:27:496 2026 ... WMESH/...` | 解析 1 条 |
| `Jul 3 19:19:27 host ... WMESH/...` | 解析 0 条 |
| `%Jul 3 19:19:27 2026 ... WMESH/...`（无毫秒） | 解析 0 条 |
| `%jul 3 19:19:27:496 2026 ... wmesh/...`（大小写变化） | 解析 0 条；预筛选先丢弃 |

这证明当前函数不是通用 RFC3164 事件入口，而是特定 terminal-monitor 形态的解析器。不能仅凭 `WmeshRealtimeParser` 的 `IGNORECASE` 结论推断 Active-Link terminal parser 同样兼容。

## 4. 发现项

### W301-01：RFC3164 年份变体会错位 hostname

- 严重度：**P1，待业务路由确认**。
- 位置：`src/netconsole/services/local_network_services/protocols.py:253-258`。
- 复现条件：RFC3164 月日时间后出现 `YYYY hostname`，且消息进入 `parse_syslog_record()`。
- 影响：`hostname`、`app_name` 和后续依赖设备名的 WMESH 关联可能错位；原始 `raw` 仍被保留。
- 证据状态：代码行为 **VERIFIED**；是否影响真实 Product 业务 **NOT VERIFIED**。
- 建议：由 ROG/协议负责人先以脱敏 Golden 样本确认 H3C 变体，再以最小兼容规则补充解析和端到端测试；不要用 hostname 推断设备身份。

### W301-02：Active-Link parser 拒绝标准 RFC3164/无毫秒/大小写变体

- 严重度：**P1，输入样本确认后处理**。
- 位置：`online_mr_terminal_log_parser.py:34-44,162-169`。
- 复现条件：没有行首 `%`、没有毫秒，或 WMESH 标识大小写变化。
- 影响：`MESH_ACTIVELINK_SWITCH` 事件可能被静默跳过；没有异常或丢弃原因返回。
- 证据状态：代码行为 **VERIFIED**；真实设备采用哪种输入 **NOT VERIFIED**。
- 建议：不要直接放宽为任意文本；先把协议形态纳入 Golden fixture，再让预筛选与正则共享大小写策略，并为拒绝原因/计数补测试。

### W301-03：无年份时的年份语义未封装跨年策略

- 严重度：**P2，业务规则待确认**。
- 位置：`parse_h3c_log_datetime()` 与 `_parse_device_time()`。
- 现状：无年份时分别依赖 `fallback_year`、当前年份或 `receive_time.year`；未见基于接收时间的最近年份选择、跨年边界诊断或来源时区字段。
- 风险：年末/年初回放可能出现设备时间年份偏差；不能以此静态证据直接判定现场数据错误。
- 建议：由 Golden 规范明确“无年份”的来源时区、接收窗口和跨年容忍度后再改实现。

### W301-04：没有真实 H3C Golden/Product 证据

- 状态：**BLOCKED / NOT VERIFIED**。
- 当前已有：`tests/fixtures/ground_unattended/h3c_mr_syslog_3cd.txt`、`tests/test_ground_unattended_foundation.py`、`tests/test_ground_unattended_syslog_field_validation.py`、`tests/test_v2_syslog_radio_event.py` 等合成或直接 parser/业务函数测试。
- 缺少：不可变原始样本、manifest/digest、已核证 hostname/year/time expected、正式 Product 入口运行、Raw→Facts→Current→History 对账。
- 结论：现有测试可以证明部分函数行为，不能证明真实 H3C 兼容性或产品链路完成。

## 5. 现有测试与缺口

| 资产 | 已覆盖 | 未覆盖 |
|---|---|---|
| `tests/test_online_mr_collection.py` | terminal-monitor `%...:496 YYYY` Active-Link、空链路/MAC-only endpoint | RFC3164 无 `%`、无毫秒、大小写变体；Product 四库闭环 |
| `tests/test_ground_unattended_foundation.py` | 合成 WMESH Active-Link、事件字段和部分 hostname | 真实 Golden、通用 syslog record 的 hostname/year 结果 |
| `tests/test_ground_unattended_syslog_field_validation.py` | 直接 `WmeshRealtimeParser` 的 device_time/family/event_type | `parse_syslog_record()` 到正式写入链路 |
| `tests/test_v2_syslog_radio_event.py` | fixture 分类、WMESH 识别、未知/异常状态 | 真实样本、年份回卷、跨时区和历史分页 |

本环境 `python -m pytest --version` 返回 `No module named pytest`，故本轮没有执行 pytest；不能把上述测试文件的存在写成 PASS。三个相关 Python 文件已通过 `py_compile`（静态语法检查，**VERIFIED**）。

## 6. 建议给 ROG 的最小后续任务

1. 先登记脱敏 H3C Golden 样本和来源协议形态，不先改宽正则。
2. 为年份后置的 RFC3164 变体定义 hostname/app/message 的明确契约。
3. 将 Active-Link 的 terminal-monitor 形态与 RFC3164 syslog 形态分开测试，避免一个 parser 误吞另一种协议。
4. 增加正式 Product 入口测试，至少对 Raw receipt、解析字段、失败保留 Raw 和 History 回读做断言。
5. 在 Windows/实际 Product 环境复验；Linux 静态探针不能代替该验收。

## 7. 结论

**PARTIAL**：WMESH 事件识别和合成输入解析已有实现；RFC3164 年份/hostname 兼容和 terminal Active-Link 形态覆盖存在可复现缺口；真实 Golden 与 Product 验收尚未提供。没有生产代码修改，没有把 W301 标记为修复完成。
