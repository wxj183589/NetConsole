# Comware V5/V9 兼容性定向验收

日期：2026-12-10

任务：NetConsole 剩余未完成任务 P1——Comware V5/V9、AC 管理、FIT-AP、AP 组/无线业务、LLDP、Mesh、接口和身份关联边界复核。

代码基线：`github/main@679c6094717cba6482c4871dcf8d54bce30134b1`
专项分支：`codex-A/comware-v5-v9-compat-20261210`

## 结论

专项状态：**PARTIAL**。

当前自动化解析和能力边界证据可复核；V5 AC 的离线回放、V7/V9 设备库存 Golden、V9 既有真实 AC 证据均保留。当前本轮没有新的已授权 V5/V9 设备连接，也没有新增现场原始回显，因此不把模拟器、合成 fixture 或历史现场记录升级为本轮现场 PASS。

本轮未修改产品代码；现有实现已覆盖本任务可安全确认的边界。需要真实设备输入的部分继续保持 `NOT VERIFIED`，而不是增加未经验证的通用命令或版本猜测。

## 能力矩阵

| 范围 | 本轮证据 | 状态 | 边界 |
| --- | --- | --- | --- |
| Comware V5 AC/FIT-AP | V5 版本识别、只读 AP 能力解析、`display wlan ap all` 地址台账、`-NA-` 离线 AP、AP 状态和可选 `display wlan ap-model` 回放 | `PASS`（自动化/离线） | 仅限无线控制器只读能力；V5 交换机设备库存、接口、光模块、LLDP 设备详情未宣称支持 |
| Comware V7 AC/设备库存 | 既有 V7 合成 CLI 与 AP/设备 Parser 回归 | `PASS`（自动化/离线） | 不外推到其他型号、Release 或现场交互 |
| Comware V9 AC/FIT-AP | 既有 V9 只读 AC/FIT-AP/LLDP/API/GUI 现场记录；本轮 V9 Golden 与能力选择回归 | `PASS_WITH_LIMITATION` | 现场证据属于既有 HZ10/WX3540X 范围，不外推到所有 V9 型号/Release |
| Comware V9 设备库存 | `h3c_comware9_synthetic.json` Golden、设备详情/接口/光模块/LLDP 回放 | `PASS`（自动化/合成） | 本轮未重新连接 V9 交换机；不替代现场设备验收 |
| AP 组、无线业务、AP 信息 | H3C AP 列表、状态、型号、序列号、地址、Radio、AP Group 和 V5/V9 形状用例 | `PASS`（自动化/离线） | 真实 AC 主备、厂商型号差异和完整命令输出仍需现场复核 |
| LLDP、接口、身份/MAC 关联 | H3C Parser、设备库存回放、LLDP identity 和接口 shadow 定向回归 | `PASS`（自动化/离线） | 未新增跨站点或模糊身份匹配；真实链路拓扑未在本轮复采 |
| Mesh | 现有 Mesh-Link/身份重映射定向覆盖可运行 | `PASS`（自动化） | 本轮没有新的 V5/V9 现场 Mesh 原始回显；现场主备和长期运行仍未验证 |

## 实现边界核对

1. `resolve_h3c_capability()` 只为已解析的 Comware `V5/V7/V9` 选择无线控制器能力；V5 不是默认降级为 V7。
2. V5 仅允许无线控制器只读能力。未登记的 CPU、内存等通用能力会返回明确的 `DeviceCommandProfileNotFound`，不会猜测 V5 命令。
3. 设备库存命令 Profile 当前只登记 V7/V9 通用设备库存能力。`H3C_COMWARE_SUPPORTED_MAJORS` 保持 `V7/V9`，因此 V5 交换机详情不会被误判为已支持。
4. V5 AP 地址台账保留 `-NA-` 记录，并按精确 AP 名称或规范化 MAC 合并；不使用模糊名称、IP 或跨站点猜测建立身份。
5. 可选命令失败只形成结构化跳过/`PARTIAL` 结果，已成功的 FIT-AP 资源不会因 AC 概览命令缺失而被清空。
6. 本轮没有新增真实设备命令、写操作、配置模式、保存、重启、Production 数据访问或数据库迁移。

## 证据入口

- V7/V9 设备库存回放输入：`tests/fixtures/device_cli/h3c_comware7_synthetic.json`、`tests/fixtures/device_cli/h3c_comware9_synthetic.json`。
- V7/V9 归一化 Golden：`tests/golden/device_inventory/h3c_comware7_synthetic.json`、`tests/golden/device_inventory/h3c_comware9_synthetic.json`。
- V5 AC 地址台账、AP 状态和不支持概览的回归：`tests/test_ac_management.py`。
- 版本与能力选择边界：`tests/test_device_command_profile_service.py`。
- 设备库存、接口和 LLDP 回放：`tests/test_device_inventory_replay.py`、`tests/test_h3c_parsers.py`、`tests/test_interface_discovery_shadow.py`、`tests/test_lldp_discovery_identity.py`。
- 既有 V9 现场记录：`docs/development/H3C_COMWARE_V9_CAPABILITY_ACCEPTANCE.md`。该记录是历史证据，本轮不重新声明为现场复验。
- 兼容性总边界：`docs/device-management/DEVICE_COMPATIBILITY.md`。

## 本轮测试

核心兼容性定向集合：

```text
.venv/Scripts/python.exe -m pytest -q \
  tests/test_device_command_profile_service.py \
  tests/test_device_inventory_replay.py \
  tests/test_device_compatibility.py \
  tests/test_h3c_parsers.py \
  tests/test_h3c_collect_service.py \
  tests/test_interface_discovery_shadow.py \
  tests/test_ac_management.py \
  -k "comware or v5 or v9 or inventory or profile or replay or lldp or ap_model"
```

结果：`162 passed, 278 deselected`。

更宽的 AC/LLDP/接口/Mesh 交叉集合结果：`264 passed, 1 failed, 43 deselected`。唯一失败为 `tests/test_ac_domain_job.py::test_ac_fit_ap_collect_terminal_payload_is_bounded_for_large_snapshot` 的 payload 严格字典断言；该失败发生在既有终端结果契约，未涉及 Comware V5/V9 解析或能力选择，本轮不将其隐藏，另列为后续修复项。

## 现场缺口与下一步

要关闭本专项，需在授权、只读、可回收的设备环境分别取得并脱敏保存：

- V5 AC：`display version`、`display wlan ap all`、`display wlan ap all address`、`display wlan ap all radio`、`display wlan ap-model`、`display wlan ap-group`、`display wlan ap all lldp`，以及适用的 Mesh-Link 原始回显；
- V9 AC/交换机：版本、AC/FIT-AP/AP Group/Radio/LLDP，以及设备详情的接口、光模块和邻居命令；
- 同一设备的原始字节、分页行为、命令成功/不支持状态和设备型号/Release。仅在回放逐字段稳定后，才考虑登记新的型号或 Release override。

现场输入缺失时，状态保持 `PARTIAL` / `NOT VERIFIED`。不使用模拟器结果替代现场设备，不访问 Production，不复制完整真实数据根。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
REAL_DEVICE_CONNECTIONS=0
```
