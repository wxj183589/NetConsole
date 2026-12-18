# D19 · 轨旁 AP 双侧光功率采样时间（M09 局部）

基线 `1adb0bcf`。C15 清单的实际条目是 **M09 轨旁 AP 业务与光衰**（第 24 行）；M04/M05 为组织/线路拓扑及轨道基础资料，不宣称已迁移。

## 修复与边界

- 产品调用链：`GET /api/rail-transit/trackside-ap-business/rows` → `TracksideApBusinessQueryService.list_rows` → 既有轨旁快照构建 → `build_trackside_ap_business_rows` → 两侧 `OpticalObservationDTO` → `TracksideApBusinessView` 的两个 `NcOpticalEvidence` 单元格。
- 交换机现值、最后已知值只展示各自 DOM 事实的 `collected_at`。在标准侧别 DTO 的 `collected_at` / `last_known_collected_at` 传递该事实。旧 API 的 `switch_optical_updated_at` 等继续提供原来意义的更新时间，`switch_interface_updated_at` 继续单独保留端口更新时间，不覆盖旧字段。
- 在 FIT-AP 光模块事实与资源资料合并前绑定本侧光学采样时间；无 AP 光模块事实时，AC FIT-AP 资源及另一侧不能替 AP 补写时间或生成测量。
- 原有双向计算使用两侧实际记录的 DOM 时间；缺时仍输出 `STALE_SAMPLE`（时间证据不足），超出原有 30 分钟窗口不出光衰结果。单侧真实光功率仍能显示；不把未测值当零。既有 H3C 正常计算、ZTE 门禁、拓扑和采集使命未改。
- 仅收紧这一产品读/计算链。现有仓库写入默认时间、历史数据迁移、旧格式时间溯源、其他页面和现场数据验收不属本切面；本次没有为已入库的 `collected_at` 推断是否历史补写，也未将它升级为设备时钟或原始传输时间。

## 云端验证

- 隔离库写入独立的交换机 DOM、AP DOM、FIT-AP 资源和端口事实，经真实 HTTP JSON 校验两侧采样及旧更新时间。只有交换机 DOM 时 AP 不出现测量或采样时间；最后已知的 Rx 不借用另一条数据的时间。
- H3C 样本缺时、实际相差两小时但同时写入，两种情况均不产生双向光衰；原有五分钟正常计算仍通过。
- Renderer 真实 Vue 组件 75 项通过：验证双方原始 `datetime` 各自绑定，以及 AP 缺测时不沿用交换机或端口更新时间。不是 Electron/Windows 验收。
- 相关 Python 回归中既有导出 SERVER 用例在 Linux 启动 Windows 工具解析时失败，不能据此报告完整导出/本地验收通过。没有现场连接或使用真实数据。
