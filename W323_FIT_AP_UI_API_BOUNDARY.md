# W323｜FIT-AP UI/API 边界

基线：`nc-v2@4e326890e7ac56a7f28178f9f6d227afa01e189b`。

## 1. 目标边界矩阵

| 能力 | 普通设备 UI/API | AC 管理 UI/API | FIT-AP 无线 UI/API |
|---|---|---|---|
| 创建/编辑/退役普通设备 | 允许 | 可查看关联 AC | 禁止 |
| 创建/编辑/退役 AC | 普通设备域 | 允许 AC 管理 | 禁止直接修改 AC |
| 发现 AP | 禁止 | 允许对所属 AC 发起 | 仅作为 AC wireless 操作 |
| AP 列表/详情 | 不返回 AP 作为普通设备 | 查看所属 AP | 允许按 AP ID 查看 |
| AP 光衰/Radio/WLAN | 禁止 | 从 AC 进入 | 允许详情/历史/Raw |
| AP 历史/证据 | 禁止普通设备 API 伪装 | 允许按 AC scope | 允许按 AP identity 回放 |
| 普通设备批量退役 | 只作用普通设备 | 显示阻止的 AP 依赖 | 不应影响 AP |

## 2. 当前路由与边界证据

当前主线存在：

- `/api/v2/integer/catalog/devices` 及 device detail/create/replace/batch routes（`v2_persistent_catalog.py`）；
- `fit-ap-resources`、`fit-ap-optical`、`fit-ap-point-metadata` 专用 Product routes；
- Renderer `V2IntegerDeviceManagementView.vue` 通过 `kind !== 'fit_ap'` 隐藏普通列表中的 AP；
- `AcControllersView.vue`、`AcFitApConnectionHistory.vue`、`V2FitApOpticalPanel.vue` 等独立消费者。

当前问题：后端通用 `save_device` 仍接受 `kind='fit_ap'`，因此 UI 过滤不是安全边界。独立化必须让普通 API 从入口上拒绝 AP，并由 AC wireless API 负责 AP 写入。

## 3. 建议 API 语义

可以复用现有 URL 以降低 UI 迁移，但响应必须带明确 `entity_kind=fit_ap`，并在服务层执行：

```text
site_id + ac_id + fit_ap_id + task/session/generation + evidence/receipt
```

建议的业务操作：

- `POST /api/v2/integer/catalog/ac/{ac_id}/wireless/discover`
- `GET /api/v2/integer/catalog/ac/{ac_id}/fit-aps`
- `GET /api/v2/integer/catalog/fit-aps/{fit_ap_id}`
- `GET /api/v2/integer/catalog/fit-aps/{fit_ap_id}/optical`
- `GET /api/v2/integer/catalog/fit-aps/{fit_ap_id}/history`

路径是否最终采用由 ROG 公共 API 决策；本文件不改变当前契约。

## 4. Renderer 交互规则

- 普通设备页面不得出现 AP 新建/编辑/退役按钮；后端也必须拒绝伪造请求。
- AP 页面显示 AC 归属和身份域，不把 IP 放在主身份位置。
- 发现按钮显示“已受理/运行中/完成/部分完成/失败/未核证”，不能把受理显示为成功。
- 详情无 Current 时显示未知/未确认原因，并保留 Raw/History 入口。
- 任何跨 AC、跨 site、旧 generation 响应显示明确错误，不降级为空成功。
