# Four-DB Product Closure

核验日期：2026-12-31（UTC+08:00）  
状态：**PARTIAL**

## 数据边界

本轮不覆盖、重建、迁移或清理 `D:/NetConsoleData-dev-v2`，不读取 V1 作为可写数据源，不连接真实设备。以下物理数据库统计来自既有 Dot VLAB 独立副本审计提交 `65c99d044a305f223a9e2357d50099768eeebe10`，不是本轮重新打开生产库的结果。

## Static / Dynamic / Tasks / History

既有现代 SQLite 3.50.4 只读审计：4 个局点目录、16 个库，`integrity_check`/`quick_check` 16/16 PASS，外键违规 0；源码 `site_meta` 精确版本为 3。Navicat 16.3.7 自带 SQLite 3.35.5 不支持 `STRICT`，错误码 11 是工具版本/Schema 语法不兼容，不是已证实的页损坏。不能为兼容旧工具删除 STRICT、VACUUM、重建或迁移数据库。

跨库业务闭环仍 PARTIAL：9001 既有副本有 SYSLOG RAW_ONLY 历史的设备/地址/会话来源缺口；1、2 的 Dynamic/Tasks/History 早期快照几乎无业务记录，物理完整性不等于负载闭环。完整 Raw receipt、当前 Product 冷启动和长期恢复尚未验证。

## FIT-AP 身份与 AC 从属

既有脱敏统计：局点 1 有 800 个 devices、683 个 FIT-AP、683 条 `fit_ap_ac`；局点 2 有 1,026 个 devices、950 个 FIT-AP、950 条关系；两者无孤儿或错误父子种类。9001 有 1 个无 AC 关系的 FIT-AP，来源 UNKNOWN，不删除。FIT-AP 具备独立正整数身份，不能按 IP、名称或当前 AC 模糊合并。

FIT-AP 是 AC 的子资源，不是普通顶层设备清单。当前分支新增的最小修复（`3b2570f5b6d508eedb94e5f3d76b8d687a0d686b`）：

1. 普通 inventory 默认加入 `d.kind <> 'fit_ap'`；显式把 `fit_ap` 当普通 inventory 类型请求时返回 400。
2. 普通单设备 DELETE 只在显式 `ordinary=True` 时拒绝 FIT-AP，底层迁移/采集/专用资源调用保持原语义。
3. 普通 batch-retire 在写入前拒绝包含 FIT-AP 的精确快照，返回 409，不改变任何选中设备。
4. Renderer 普通筛选/新建不提供 FIT-AP；从 AC 详情打开的 FIT-AP 保留查看与专用资源路径，普通退役按钮禁用。

这不删除 FIT-AP 身份、AC 关系、Raw、Facts 或 History，也不改变四库 Schema。

## DHCP 与地址历史

本轮不实现 DHCP 租约模型，不把管理地址或当前 IP 解释为历史租约。D14 的 716 个跨 MAC/SN/UUID 同地址组缺少有效期，DHCP/换机结论保持 UNKNOWN；历史地址/MAC 周期必须使用已有原生 evidence contract，不能由当前 IP 回填。

## 验证边界

- 当前普通 Product API 入口：3 个定向测试 PASS。
- 既有 VLAB 16/16 物理完整性：PASS（历史独立副本证据）。
- 当前真实四库 Raw → Facts → Current/History 运行闭环：NOT VERIFIED。
- Navicat GUI、Electron、Windows、现场 AC/FIT-AP、DHCP 真实性：NOT RUN/UNKNOWN。

