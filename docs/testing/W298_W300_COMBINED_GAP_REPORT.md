# W298–W300｜综合缺口报告

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w298-w300-test-hardening` |
| 生产代码修改 | 0 |
| 测试新增 | W298 时间轴 3 个场景；W299 Product 身份 2 个场景；W300 无新增，复用既有高价值资产 |
| 综合状态 | PARTIAL |

## 1. 已交付测试候选

| W | 文件 | 重点 |
|---|---|---|
| W298 | `tests/test_w298_cross_source_time_contract.py` | Online MR 三来源交错、双时间字段、跨页顺序、重复 offset、Ground WMESH 双时间 |
| W299 | `tests/test_w299_fit_ap_product_identity_contract.py` | 两个 FIT-AP 复用活动 IP 的 Product 拒绝；缺 predecessor 证据不提交换机 |
| W300 | `tests/test_v2_native_three_source_pause.py`、`tests/test_v2_product_cross_source_managed_drain.py`、`tests/test_v2_resident_mixed_syslog_probe_recovery_gap.py` | 最新主线已有的多源停止/暂停、writer exit、冷恢复、排空、Socket/进程/句柄测试 |

## 2. 仍未验证的真实问题

1. MR/MESH 设备时间异常的现场分布、设备时区和 Online MR 超阈值策略仍需 Golden/现场确认。
2. FIT-AP DHCP 改址、不同设备历史 IP 复用和实际 AC 输出仍是合成数据，未完成 Windows/现场对账。
3. W300 的 Product child/Windows control 测试尚未在当前环境执行；不能把源码存在写成 PASS。
4. Electron 正式打包强退后的进程树、Socket、文件句柄和 appData 恢复证据未提供。
5. 当前 Cloud Python 缺少 pytest；本轮没有安装全局依赖、没有重建 venv。

## 3. 结果分类

| 结果层 | W298 | W299 | W300 |
|---|---|---|---|
| 代码/测试设计 | VERIFIED | VERIFIED | VERIFIED |
| pytest 当前执行 | BLOCKED | BLOCKED | BLOCKED |
| 隔离 Product | NOT VERIFIED | NOT VERIFIED | PARTIAL（有资产，未执行） |
| Windows native | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| Electron 实际运行 | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |
| 真实设备/Golden | NOT VERIFIED | NOT VERIFIED | NOT VERIFIED |

## 4. 不应采取的替代方式

- 不以 Linux `py_compile` 或静态检查代替 pytest。
- 不删除 Windows skip 来获得通过。
- 不把 Repository-only 身份测试当作 Product 级验收。
- 不把模拟 child 的恢复结果当作 Electron 实际恢复。
- 不在未确定现场时间语义前修改生产时间校正策略。
