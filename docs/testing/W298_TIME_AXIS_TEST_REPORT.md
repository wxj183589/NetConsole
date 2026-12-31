# W298｜MR/MESH 跨来源时间轴测试报告

| 项目 | 值 |
|---|---|
| 基线 | `9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 分支 | `cw/w298-w300-test-hardening` |
| 新增测试 | `tests/test_w298_cross_source_time_contract.py` |
| 生产代码修改 | 0 |
| 当前状态 | PARTIAL；测试候选已准备，pytest/Windows 尚未执行 |

## 覆盖内容

新增测试不改变生产时间策略，直接从已有 Online MR query service 和 Ground WMESH repository/monitoring 边界验证：

1. analysis、switch history、switch realtime 三来源时间交错时，跨页结果按显示时间排序。
2. `local_time`、`device_time` 不互相覆盖，来源字段仍可区分。
3. `limit/offset` 重复读取返回相同结果且没有重复 event ID。
4. Ground WMESH 列表和 monitoring read model 同时保留设备时间、接收时间和时间来源。

测试只使用隔离 SQLite 和合成记录；没有把合成数据当作现场兼容性证据。

## 现有测试复用

- `tests/test_online_mr_query_service.py`：单来源分页、相同时间整数 tie-break、switch display clock。
- `tests/test_ground_unattended_timeline_v2.py`：Ground timeline 的双时间字段和过滤。
- `tests/test_ground_unattended_history_query.py`：History cursor 的稳定分页。
- `tests/test_ground_unattended_monitoring.py`：WMESH monitoring/indexed evidence 的 site/run/identity 限定。

本提交只补缺失的三来源交错组合，不重复上述单域测试。

## 验证状态

| 检查 | 结果 |
|---|---|
| 当前源码 SHA | VERIFIED：`9d2b3510358de1e63dd688dca97a763170a42bbb` |
| 测试源码语法 | 待执行 `python -m py_compile` |
| pytest 定向执行 | BLOCKED：当前 Cloud Python 未安装 pytest；未安装全局依赖 |
| Windows/Linux 时区 parity | NOT VERIFIED |
| Electron/Product 真实入口 | NOT VERIFIED |
| 真实 WMESH/MR/G1 数据 | NOT VERIFIED |

## ROG 执行命令

在项目 Windows venv 或 CI 中执行：

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short `
  tests\test_w298_cross_source_time_contract.py `
  tests\test_online_mr_query_service.py `
  tests\test_ground_unattended_timeline_v2.py `
  tests\test_ground_unattended_history_query.py `
  tests\test_ground_unattended_monitoring.py
```

随后以固定 Windows/Linux 时区各运行一次，并用 W293 的脱敏 WMESH 样本补充 Golden 证据。测试通过不能替代 Windows Electron 或真实现场验收。
