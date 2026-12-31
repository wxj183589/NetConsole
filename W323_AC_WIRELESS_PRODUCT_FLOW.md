# W323｜AC 无线管理产品流程

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。本流程是目标产品设计；当前主线有相应消费者，但独立 FIT-AP Static 实体尚未实现。

## 1. 产品主流程

1. **AC 建档**：普通设备管理只创建 `kind='ac'` 的 AC 普通设备，完成站点/组织/管理地址和连接检查。
2. **进入 AC 无线管理**：用户从 AC 详情进入无线资源，不从普通设备列表创建 AP。
3. **发起盘点**：Product 提交 `site_id + ac_id` 的 `dis wlan ap all` 任务；由统一 Scheduler/Owner/CollectionEngine 管理生命周期。
4. **保留原始证据**：collector 先生成 Raw receipt，绑定 task/session/generation/source/received_at。
5. **身份核验**：以 AC scope 下的 APID、序列号、MAC 和原始证据核验。冲突/缺失只能形成 `AMBIGUOUS`/`UNCONFIRMED`，不能自动建确认身份。
6. **静态注册/更新**：核验通过后写独立 `fit_aps` 和 Radio/WLAN 静态资源；重复盘点幂等更新，不创建重复 AP。
7. **AP 列表**：AC wireless 页面只显示该 AC 下的 FIT-AP，显示在线、最近观察、光衰/无线摘要和证据状态。
8. **AP 详情**：详情展示 AP identity、归属、物理位置、Radio/WLAN、最新有效状态、异常和 Raw/History 入口。
9. **按 AP 查询**：光衰、连接事件、历史和 Raw 回放均使用 `fit_ap_id + site_id + AC scope`，不使用 IP 作为身份。
10. **缺失/恢复**：AP 未发现不删除身份；再次发现且核验通过复用原 ID。新硬件需要新 ID，物理位置继承要有显式证据。
11. **AC 更换**：两次 AC 盘点证据核验通过后创建新的 assignment period；不把换 AC 自动当作换 AP。
12. **退役**：AC/AP 退役为显式业务操作，阻止级联删除 Raw/History；普通设备批量退役不触碰 FIT-AP。

## 2. 当前代码映射

| 流程 | 当前源码证据 | 现状 |
|---|---|---|
| AC/FIT-AP discovery | `src/netconsole/backend/v2_persistent_fit_ap_discovery.py` | 有实现；底层仍写 `devices + fit_ap_ac` |
| AP resources | `src/netconsole/backend/v2_persistent_fit_ap_resources.py` | 有专用查询/资源消费者 |
| AP optical | `src/netconsole/backend/v2_persistent_fit_ap_optical.py` | 有 Product API/生命周期消费者 |
| AP target | `src/netconsole/repositories/v2_persistent_fit_ap_target.py` | 有严格 scope/ID 模型，但仍 join 旧 Static 域 |
| AC catalog | `src/netconsole/backend/v2_persistent_catalog.py` | 共享 scheduler 参数注入，不能仅据此判定完整执行 |
| Renderer | `apps/desktop_renderer/src/views/ac-management/AcControllersView.vue`、`views/devices/V2FitApOpticalPanel.vue` 等 | 有 AC/AP 页面；普通设备视图靠过滤隐藏 AP |

## 3. 产品结果判定

- 受理/创建任务 ≠ AP 盘点成功；页面必须区分 `READY/RUNNING/PARTIAL/FAILED/UNKNOWN`。
- Raw 存在 ≠ 身份已核证；`RAW_ONLY` 必须可见且不能显示为在线成功。
- Facts 解析成功 ≠ Current 可发布；必须经过 generation/site/identity guard。
- Current 成功 ≠ History 已完整；详情必须可追溯 receipt 和原始输出。
