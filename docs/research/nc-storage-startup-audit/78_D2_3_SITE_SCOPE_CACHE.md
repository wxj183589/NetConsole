# D2.3｜多局点作用域、缓存与启动身份报告

更新时间：2026-12-12

状态：`PASS`（代码隔离和定向回归）；`PARTIAL`（同进程长时切换）

## 1. 发现的问题

在本轮修复前，真实只读 Electron 启动的 Dashboard 已经显示目标小局点，但 AC 页面仍按旧 `app_config.current_site` 显示 HZL10。该现象不是数据缺失，而是服务层绕过 Active Site Context 的作用域污染：同一进程的页面可能拿到旧局点结果。

本轮没有观察到 Reader page cache 因同一设备 ID 或 Link ID 在两个局点之间直接串用；但原有页面身份缺陷足以造成跨局点请求误读，不能只靠清空缓存规避。

## 2. 实施的隔离规则

缓存/请求身份至少包含：

```text
site_id
source_type
schema_or_column_contract
observable_file_revision
query_time_range
filters
page/page_size/cursor
```

公共 API 的 `expected_site`、清理 payload 的 `site_id` 和当前服务作用域比较通过物理目录解析：

- 稳定 ID 能在 `site_registry.json` 中解析时，与物理目录名视为同一局点；
- 任一引用无法解析时返回不匹配，不进行模糊匹配；
- 不把设备名、站名或 MAC 文本当作跨局点身份键。

## 3. 真实验证

| 运行 | 稳定 ID | 页面/接口证据 | 结果 |
| --- | --- | --- | --- |
| `hzdt-09` | `hzdt-09` | Runtime Context、Dashboard、AC 页面均指向杭州地铁9号线；Job Center 期望局点返回 200 | `PASS` |
| 宁波12 | `legacy-dfd356e96ea0` | 页面显示宁波地铁12号线；Job Center tasks/summary 和 AC operation-summary 均返回 200 | `PASS` |
| `hzl10` | `hzl10` | 页面显示 hzl10；AC 管理显示 HZL10 948 AP/933 在线；Ground 回放同一局点 | `PASS` |

宁波12 的 stable ID 与物理站点名称不同，正好覆盖了“缓存 key/expected site 不能只比较目录名”的情况。

## 4. 自动化回归

- `tests/test_site_scope.py`：覆盖稳定 ID/物理目录解析、未知引用和路径边界。
- `tests/test_site_storage.py`：覆盖只读快照 Site 解析且不回写配置。
- `tests/test_ac_management_query_service.py`：覆盖 AC Query Service 使用 Active Site Context。
- `tests/test_task_center_multisite_routing.py`：覆盖 Job Center 站点隔离。
- Reader 的多局点缓存身份测试已在 D2.2 通过，未改成“清空全部缓存”策略。

## 5. 仍需补齐

真实运行使用了三个独立 Electron 进程和独立运行根，证明了启动时作用域隔离，但没有在一个进程内执行完整 A→B→A 站点切换、旧请求取消、缓存命中和长时 RSS 采集。因此“同进程切换无污染”最终状态仍为 `NOT VERIFIED`，下一步应在不写真实数据的专用切换 harness 中补测。

