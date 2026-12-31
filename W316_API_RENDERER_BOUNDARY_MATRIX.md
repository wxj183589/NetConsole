# W316｜API/Renderer 边界矩阵

起始基线：`nc-v2@9d2b3510358de1e63dd688dca97a763170a42bbb`；结束回读：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。Renderer/API 边界未因增量主线提交而结构性改变。

| 层级 | 普通设备 | AC | FIT-AP | 风险/验收 |
|---|---|---|---|---|
| Renderer 入口 | `V2IntegerDeviceManagementView.vue`、`DeviceManagementView.vue` | 设备详情/AC资源视图 | `V2FitApOpticalPanel.vue`、AC/FIT-AP history panels | 需要证明路由不会把 AP 写操作交给普通页 |
| Renderer API | `v2DeviceInventory.ts` `/catalog/devices*` | AC resource APIs | `v2FitApOpticalScope.ts`、`v2AcFitApConnectionHistory.ts`、`v2AcResourceBatch.ts` | API 命名已分开，但 device_id 仍可表达 AP |
| Backend route | `/api/v2/integer/catalog/devices*` | `ac-fit-ap-resources/*` | `fit-ap-optical/*`、detail/history routes | 后端必须按实体类型拒绝越界写入 |
| Static identity | `devices.device_id` | `devices(kind=ac)` | 当前 `devices(kind=fit_ap)` + `fit_ap_ac`；目标为 `fit_aps.fit_ap_id` | 当前是主要结构差异 |
| Dynamic | device/AC observations | AC resource current/facts | AP optical/resource current/facts | AP facts 应显式携带 AP ID，避免仅 JSON |
| Tasks/Raw | target device | AC target | AC + AP target | receipt 必须带完整身份元组 |
| History | device/history routes | AC resource history | AP assignment/optical/history | 退役后仍可读 |

## 越界测试清单

- 普通 `/devices` POST payload `kind=fit_ap`：应拒绝或在新模型无法构造。
- 普通 `/devices/{id}` PUT/DELETE 指向 AP：应拒绝，不产生任务或 Static 变化。
- 普通 batch-retire 目标含 AP：应拒绝；不能只由前端过滤。
- `ac-fit-ap-resources` 缺 `fit_ap_id`：对需要 AP 详情的接口应拒绝/返回不确定，不按名称猜测。
- AP optical 查询使用错误 AC/地址/generation：应返回 409/404，不显示其他 AP 数据。
- 局点切换后旧 `site_id/launch_id`：应拒绝，不能污染新局点。

## 当前测试资产

Renderer 已存在：

- `V2IntegerDeviceManagementView.test.ts`：测试普通设备页隐藏 FIT-AP 创建选项和过滤行为。
- `DeviceManagementInventory.test.ts`：测试 AC/FIT-AP 列表、分页、链接、批量退役保护。
- `DeviceArchiveListView.product.test.ts`：测试 FIT-AP 历史跳转和证据范围。
- `V2FitApOpticalPanel.test.ts`、`v2AcResourceBatch.test.ts`、`v2AcFitApHistoryEvents.test.ts`：测试 API/光衰/批量历史消费者。

这些测试主要是 Renderer/Product mock 或隔离 HTTP 证据，不能替代新独立 Schema 下的真实 Product + 四库验收；本轮未执行，状态 `NOT VERIFIED`。

