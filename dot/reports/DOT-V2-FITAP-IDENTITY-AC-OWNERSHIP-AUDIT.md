# DOT-V2-FITAP-IDENTITY-AC-OWNERSHIP-AUDIT

2026-12-31 UTC+08:00 | 独立审计；固定源码 55bef44f6ae7ca1595de521d01aa6bae9e1d4d27。仅 VLAB 独立副本查询、仓库方法复现；不修改正式数据、生产源码或 nc-v2。

## 独立身份与从属关系
| 局点 | devices总数 | FIT-AP | AC数 | fit_ap_ac行 | 缺AC | 父/子种类错误 | AP管理地址 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 800 | 683 | 3 | 683 | 0 | 0 | 0 |
| 2 | 1026 | 950 | 3 | 950 | 0 | 0 | 0 |
| 9001 | 1 | 1 | 0 | 0 | 1 | 0 | 1 |
| 999001 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
- 1/2 中 683/950 个 FIT-AP 保有独立正整数 device_id 与 kind=fit_ap，全部正确关联 AC；无多父、错误父子种类、孤儿、活动 AP 关联退役 AC。devices 表是身份登记全集，非顶层设备管理清单；删除 AP 身份将破坏 Current/Facts/History。用户期望 AC 子资源入口正确，保留整数身份。
- 实际 1/2 中 FIT-AP 管理地址数为0；普通非FITAP设备均有 PRIMARY。不得伪造 AP 地址或现场扫描。AP 地址可按经核证原生机制单独登记，不以 IP 识别身份。
- 9001 有一个 FIT-AP、有管理地址与来源绑定，却无 AC、无正式局点档案。这是现存孤儿关系，不是1/2真实局点情况；来源待核证，不删除。
- 最新源码已含 fit_ap_assignment_periods、fit_ap_controller_transitions、fit_ap_mac_periods、management_address_periods、device_replacements 等原生历史契约；本批旧数据均未出现这些表。未证明历史有效区间，不得凭 IP 或现时 AC 回填。ROG 使用已存在原生扩展与显式证据，不修改旧库或公共契约。
## 结论
实体身份 PASS；1/2 当前 AC 归属 PASS；9001 关系 PARTIAL；历史 MAC/地址周期及新 Product 原生运行 NOT VERIFIED。D14/D15 UNKNOWN 继续有效。
