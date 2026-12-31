# D22｜ROG 实施与验收清单

基线 4bde678191d2451ed9ec055d6448d7e710719b84，用户第八阶段更新的最终简化方向优先于 D20/D21 旧推荐。Dot 本轮不自行实施正式 Schema。新数据库按新设计重新建立，由 ROG 在独立测试环境完成必要验证后另行确认正式数据根切换；不迁移 V1/V2 旧历史，不建立复杂身份签发基础设施，不开展 DHCP 地址周期研究。

| 序号 | 任务/验收 | 证据及预期 | 本轮 |
|---|---|---|---|
| 1 | 独立 devices / fit_ap_devices 各自 INTEGER PK；普通表禁止 fit_ap | 同表 ID 唯一；站点1/2两表重号合法；明确类型和局点，跨域零误关联，不建双 registry/复杂 CONTROL | 独立真实拓扑原型 PASS；正式 NOT VERIFIED |
| 2 | AC 只在普通设备域管理，AP 有已核证 AC 父；允许零子 AC | 杭9 117/683、杭10 76/950；1633 条关系 exact；错 kind、无父、跨站拒绝；普通和无线 CRUD 路由分别受控 | 原型 PASS；Product NOT VERIFIED |
| 3 | 独立数据根空库初始化、四库版本一致 | 只在明确 VLAB 目录执行，以新库结构，不自动覆写现有正式根或原始数据；完整性/FK/重启冷读 | 原型 Static PASS；正式 NOT VERIFIED |
| 4 | 获取 AC 清单（dis wlan ap all）与最新 AP 观察 IP | 记录原始命令出处、时间和有效字段；IP 只供有明确采集语义的最新观察，不作 ID、不要求旧 AP 地址数据；未知缺失保留 | NOT VERIFIED |
| 5 | Radio/WLAN 子资源、AP 光衰 | AP→Radio→WLAN 的严格父链；光衰绑定 FIT_AP typed subject/真实原始证据，不能给碰撞号的普通设备；无真实资料保持 UNKNOWN | 原型关系可测试；真实 NOT VERIFIED |
| 6 | Tasks / Dynamic / History 跨文件引用 | AC 采集任务 actor=普通 AC；AP subject 是独立可验证目标；source/session/generation、site/typed key 与 receipt 一致，Current不覆盖错目标；站点级 SYSLOG 空 target 合法 | 见四库合成验证；Product NOT VERIFIED |
| 7 | 退役/删除与历史 | AC 含活动 AP 禁止退役/删除；AP缺少一次观察不等于退役；历史/Raw 保留原 ID/owner；禁止 SQL cascade 清历史 | 原型负例 PASS；正式 NOT VERIFIED |
| 8 | 正常操作与停止、恢复、真实四库冷读 | Product UI→IPC→Owner→Tasks/Raw/Facts/History；准确 AC/AP、真实 Raw 摘要、停止、新进程冷读及资源释放，区分未封存与已封存 | NOT VERIFIED |
| 9 | Golden 回归 | G0 19 G1 21，G2 0；优先真实 parser 与关系断言，适配新类型目标；合成反例不是 G2，缺 AC command/Radio/WLAN/optical/RFC5424 实际样本仍待授权核证 | 已有资产覆盖，真实 Product NOT VERIFIED |

## P0 实施边界（不额外扩展）

- 当前 producer/consumer 仍依赖旧混合表及通用 device_id。改为新业务实体与 typed target 必须同步更新四库、API/Repo、GUI 和 Raw 绑定，不允许只改表或仅做 UI 隐藏。
- 同一个数字可以在普通和 AP 表复用；只有 `(site_id,entity_kind,entity_id)`（以及捕获时必要的 owner/source/时间上下文）能定义通用跨域引用。直接 AP 端点须为真实 AC 最新观测，不能借 AC address_id 作为 AP 端点。
- 需要真实端到端证据的事项，不因合成测试 PASS 或历史分类已核证而标为 Product。
- 不以 D21 候选 CONTROL/anchor/RESERVE 全套作为当期门禁；留必要同根数据库初始化、约束、正确性、任务证据及正常停止恢复能力，不追求跨根永久编号或复杂分布式签发机制。

若 ROG 确认产品实际新 schema 与测试原型一致，再在新 VLAB 用真实脱敏样本按照契约执行。待获得最终提交 SHA 与实际 Product 证据后，Dot 再独立核证。未授权重建正式数据根。
