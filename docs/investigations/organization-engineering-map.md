# 组织结构工程地图与 AP 关联审计

2026-12-07，基线为 PR #135 的 `6c7a203f`。主工作树在 PR 分支，已有未跟踪的 `docs/reports/1.5.21/`。PR 初查为 Open、非 Draft，已按任务要求恢复 Draft。Workspace 门禁发现一个遗留未注册工作树目录和五个非标准临时目录，保留现场。

## 数据关系

```mermaid
flowchart LR
    AC["AC FIT-AP 采集"] --> AP["ap_entities 的稳定 ap_uuid"]
    AP --> ID["统一 AP Identity"]
    LLDP["交换机精确 LLDP"] --> Station["组织车站 → 交换机 → 端口"]
    ID --> Station
    ID --> Base["正式 AP 台账与原始公里标"]
    ID --> Assignment["正式 AP 工程归属"]
    Assignment --> Physical["物理 interval_uid 与方向 section_uid"]
    Design["发布项目和版本"] --> Point["稳定设计点位 ID"]
    Design --> CAD["工程轴、曲线和辅助线"]
    Point --> Derived["设计派生区间"]
    AP --> Link["活动关联和历史"]
    Point --> Link
    Base --> CAD
```

## 当前契约

- 组织结构工作台读取基础资料和 Infrastructure API。正线站工作区读取轨旁业务快照，以已确认的交换机和精确 LLDP 证据归属。AP 工程归属通过 Identity entity ID 读取独立关系，公里标来自唯一映射的正式 AP 台账。
- AP 布点设计的施工图预览负责图层、视口和筛选，CAD 绘图组件负责绘制。服务端工程预览使用连续里程轴、长短链、车站边界及辅助线资料。组织结构原有两个示意组件各自画图。
- 发布点位通过明确绑定的组织站 UID 进入组织视图。正式区间、方向区段及设计派生区间拥有不同 ID。稳定关联键沿用 FIT-AP 的 `ap_entities.ap_uuid`。普通设备 UUID 和交换机 UUID 保持自己的职责。
- 关联表对活动 AP UUID、活动点位 ID 分别实施唯一约束。现有写入事务支持 link、replace、close、unlink，检查预期发布版本及活动关联。当前 replace 是同一实际 AP 更换设计点位，缺少从同一点位原子更换实际设备的操作。现有审计保存前后状态和时间。
- 开发 Authority 中 `hzdt-09` 有 1 个发布项目、2 个版本、32 个显式组织节点、191 条 FIT-AP 资源、191 条 AP 实体及 0 条设计关联。工作簿关联和候选属于历史导入证据。此处只读打开 Canonical 局点数据库并执行聚合查询。

## 实施与消费者回归

共享施工图和 DTO 为 L3。优先复用已发布工程预览与现有 SQLite 关联事务。关联审计优先沿用现有事件存储结构，避免引入平台迁移。

1. 组织线路及车站视图读取明确对应的发布版本，共用施工图预览。实际 AP 使用发布工程轴独立投影，无法定位的设备保留在列表。
2. 复用点位与 AP 两端的关联界面，完善候选范围、里程差和审计。实际设备更换在一个事务中检查两端状态并保存历史。
3. 验证 AP 布点设计、组织线路与车站、区间投影、关系历史和权限消费者。Python 定向检查 Repository、API、车站工作区和工程坐标。Renderer 定向检查施工图、CAD、组织治理和类型。最终集成提交重跑上述消费者，真实 Electron 再验证双分辨率和隔离写入。

已有设计导出继续消费原始设计 DTO。AP Identity、采集、物理组织、正式区间写入及其缓存由现有消费者维护。前端发布地图请求随局点、车站和版本废弃，关联写入后刷新关系。所有并行工作树按 Git 注册保留。
