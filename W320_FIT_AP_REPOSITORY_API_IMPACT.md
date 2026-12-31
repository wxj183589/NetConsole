# W320｜FIT-AP Repository/API 影响分析

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

## 1. 当前 API 边界

| 能力 | 当前入口/文件 | 当前风险 | 目标边界 |
|---|---|---|---|
| 普通设备目录 | `GET/POST /api/v2/integer/catalog/devices`；`v2_persistent_catalog.py` | POST/replace/retire 仍以通用 device 目标表达 | 只接受普通设备实体；AP 目标返回 403/409 |
| 普通设备详情 | `/devices/{device_id}` | 详情聚合可能暴露 `fit_aps`，但资源域不清晰 | 普通详情不承担 AP 详情写入 |
| AC wireless 资源 | `v2_persistent_fit_ap_resources.py` | 已有专用路由，但底层 AP FK 仍指向 devices | 只接受 `ac_id + fit_ap_id + site_id`，由 AP repository 校验 |
| AP optical | `v2_persistent_fit_ap_optical.py` | scope 已区分 AP，但 identity domain 旧 | AP 独立实体/目标；Raw receipt 绑定 |
| AP discovery | `v2_persistent_fit_ap_discovery.py` | 注册函数会写 `devices` + `fit_ap_ac` | 改为 AP 专属 upsert/identity resolver |
| Point metadata | `fit-ap-point-metadata` routes | 当前使用 `fit_ap_id` 作为 devices ID | 仅接受独立 AP ID，并验证 AC 归属 |
| History | `v2AcFitApConnectionHistory.ts`、`v2AcFitApHistoryEvents.ts` 对应 API | 回放需确认 AP 域和 evidence | 历史读 API 不依赖在役状态 |

## 2. Repository 改造分层

### Static

当前 `v2_integer_foundation.py` 同时承载普通设备、AC 和 AP 的注册。目标拆为：

- `ManagedDeviceRepository`：`switch/ac/mr/other`。
- `FitApRepository`：AP 注册、确认、归属、替换、退役标记。
- `FitApResourceRepository`：Radio/WLAN 静态资源。
- `FitApIdentityResolver`：只处理 AC 盘点证据，输出 confirmed/ambiguous/unconfirmed。

`FitApRepository` 不接受普通设备 CRUD 请求；`ManagedDeviceRepository` 不接受 `fit_ap` kind。

### Dynamic/Facts/History

所有 AP 读写都需要明确：

```text
site_id, entity_kind=fit_ap, fit_ap_id, ac_id,
task_id, session_id, generation_id, receipt_id/evidence_sha256
```

`fit_ap_id` 不能被解析为 `device_id`。跨库没有 SQLite 外键时，repository/service 层必须执行 Static identity + site + AC ownership 校验。

## 3. API 契约候选（待 ROG 决策）

### 普通设备 API

- `POST /api/v2/integer/catalog/devices`：拒绝 `kind=fit_ap`。
- `PUT/PATCH /devices/{device_id}`：目标必须是普通设备。
- `POST /devices/{device_id}/replace`：不能替换 AP。
- batch retire：输入集合中出现 AP 时整批拒绝或明确跳过并返回错误；不能静默成功。

### AC wireless API

- `POST /api/v2/integer/catalog/ac/{ac_id}/wireless/discover`：执行 `dis wlan ap all`。
- `GET /api/v2/integer/catalog/ac/{ac_id}/fit-aps`：只返回该 AC 下 AP。
- `GET /fit-aps/{fit_ap_id}`：验证 site + AC 归属。
- `GET/POST /fit-aps/{fit_ap_id}/optical`：查询/发起光衰业务。
- `GET /fit-aps/{fit_ap_id}/history`：可回放已退役/换 AC 的历史，但不扩大当前归属。

现有 `fit-ap-resources`/`fit-ap-optical` 路径可以保留，但必须在响应和授权层明确 AP 实体域；是否改路径由 ROG 决策，不应在业务层偷偷兼容两套身份。

## 4. 状态与错误映射

| 条件 | HTTP 候选 | 不应写入 |
|---|---:|---|
| 普通 API 目标为 FIT-AP | 403 或 409 | devices、AP current、history |
| AP 不属于当前 AC | 409 | 目标 AP 的 current/facts |
| AP 身份冲突 | 409 | Static identity/current |
| AP 身份未知 | 422/UNCONFIRMED | confirmed fit_aps |
| 旧 generation | 409 | Current |
| Raw 已写入但 parse 失败 | 503/RAW_ONLY | 覆盖有效 Current |
| 发现重复且证据完全一致 | 200 idempotent | 新 AP 行 |

错误响应必须返回可定位的 `site_id/ac_id/fit_ap_id/task_id/session_id/generation_id`（有值时）和 evidence/receipt 引用，不能只返回“操作失败”。

## 5. Product/Renderer 影响

`V2IntegerDeviceManagementView.vue` 当前 `item.kind !== 'fit_ap'` 是防线，但不是域隔离证明。应在独立化后移除对 AP 出现在普通目录的依赖，并用 API 级拒绝测试证明普通设备批量操作不会影响 AP。

现有 `AcControllersView.vue`、`V2FitApOpticalPanel.vue`、`AcFitApConnectionHistory.vue` 等消费者可复用，但必须改为从 AC wireless API 获取 AP，而不是从普通设备目录聚合后过滤。
