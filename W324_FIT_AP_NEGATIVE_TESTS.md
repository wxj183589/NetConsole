# W324｜FIT-AP 负向测试计划

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。以下是可交给 ROG 的测试候选，未在本分支执行。

| 编号 | 输入/操作 | 预期 | 禁止副作用 | 层级 |
|---|---|---|---|---|
| N01 | 普通 `POST /devices` 传 `kind=fit_ap` | 403/409 | 不写 devices/fit_aps | PRODUCT |
| N02 | 普通 device PUT/DELETE 指向 AP | 拒绝 | AP Static/Current/History 不变 | PRODUCT |
| N03 | 普通设备批量 retire 包含 AP | 整批拒绝或显式逐项错误 | AP 不退役 | PRODUCT |
| N04 | 同名但序列号/MAC/APID 证据不同 | AMBIGUOUS | 不合并、不覆盖 | PRODUCT/GOLDEN |
| N05 | 同 MAC、不同序列号 | AMBIGUOUS | 不复用旧 fit_ap_id | PRODUCT/GOLDEN |
| N06 | 同 APID 产生两条冲突记录 | 冲突 | 不创建第二个 confirmed 身份 | PRODUCT |
| N07 | 两 AP 使用同一 IP | 各自独立 | 不按 IP 合并 | PRODUCT |
| N08 | 同 AP DHCP 改址 | 成功更新 observation | fit_ap_id 不变 | PRODUCT |
| N09 | stale task/session/generation 回写 | 409/拒绝 | Current 不被旧结果覆盖 | PRODUCT/LIFECYCLE |
| N10 | request 的 AC 与 AP 归属不一致 | 409 | 不写资源/current | PRODUCT |
| N11 | site/launch 不一致 | 409 | 不跨站点读取/写入 | PRODUCT |
| N12 | Raw receipt 不存在或 hash 不匹配 | FAILED/RAW_ONLY | 不产生成功 Facts/Current | PRODUCT |
| N13 | Raw 完整、parser 失败 | RAW_ONLY | Raw 保留，旧 Current 保留 | PRODUCT |
| N14 | AC 有在役 AP 时删除/退役 AC | 409 | 不级联删 AP/历史 | PRODUCT |
| N15 | Radio/WLAN 目标属于其他 AP | 409 | 不跨 AP 修改资源 | PRODUCT |
| N16 | 已退役 AP 继续启动采集 | 拒绝 | 不产生成功 Current | PRODUCT |
| N17 | 相同 receipt 重放 | 幂等 | 不重复 AP/History | PRODUCT |
| N18 | 旧任务恢复到新 generation | 拒绝 claim | 不重复派发/不覆盖 Current | LIFECYCLE |
| N19 | identity resolver 无候选 | UNCONFIRMED | 不创建 confirmed fit_aps | PRODUCT |
| N20 | Electron/Writer 中途退出 | recovery pending | 已写 Raw 保留，任务非成功 | ELECTRON/WINDOWS |

每个负向测试还要断言：返回错误码/状态、Static 计数、Dynamic Current、Tasks 状态、History 事件、Raw receipt 和资源释放。只检查 HTTP 状态码不足以通过。
