# D2.3｜最终验收回答与下一步

更新时间：2026-12-12

总体状态：`PARTIAL`

## 1. 最终问题回答

1. **有效局点数据集**：9 个实际存在且可读的局点数据集。
2. **Ground**：资产路径命中 7 个；杭州4号线 A/B 缺少 Ground index。**MESH**：AC Mesh-Link Raw 可用为 `hzdt-09`、`hzl10`、宁波12；旧 `mr_raw_mesh` 在 7 个局点有不同 Catalog/SQLite 现场。**Syslog**：实际文件命中 `hzl10`（668）和宁波12（59）。**Heartbeat**：路径命中 `hzdt-09`、`hzl10`、宁波12。**MR**：Online-MR 数据库 9 个局点均有文件，但记录量和 AC Raw 能力不同，不能将其统称为 AC Mesh-Link。
3. **最大规模**：`hzl10`（23.447 GiB，1,999,008 AC Link），其次宁波12（14.858 GiB，160,156 AC Link）。
4. **Schema 差异**：设备库 72–94 表、Ground 27/44/45 表或缺失、旧 MESH Catalog 1/4/7 表，且存在 v1/v2/v3 形态；`user_version=0` 不能独立代表业务 Schema。
5. **适用于所有局点的优化**：显式 Site/Source/Schema/文件 revision 缓存身份；缺失模块能力状态；只按列合同读取；站点切换取消旧请求；只读快照启动跳过写入型初始化；公共组件只做展示和交互。
6. **跨局点缓存污染**：Reader cache 直接串用未被本轮实测证明；但修复前已实际发现 Active Site Context 被旧配置绕过，导致页面作用域显示污染。修复后三个独立真实 Electron 运行和定向 API 回归均未复现；同进程长时切换仍 `NOT VERIFIED`。
7. **公共组件适应性**：小局点 Dashboard、宁波12 MESH、HZL10 AC 页面可在三个内容视口渲染且无布局溢出；虚拟列表长时 FPS、滚动、图表增量更新尚未验收。History V2 真实业务数据仍未通过，当前页面标为 Synthetic/Read-only。
8. **仍有瓶颈的局点**：HZL10 Link 冷读约 313–318 ms，AP 列表约 560 ms，Ground Heartbeat API 约 1,283 ms；宁波12 Link 冷读约 34–36 ms。正式索引未迁移。
9. **Rust 或其他新技术**：当前不需要。SQLite Link 查询、分页和 Repository 投影仍是直接瓶颈，Rust/Arrow/DuckDB 继续 `DEFER`。
10. **下一阶段优先级**：先在隔离 candidate 验证 HZL10/宁波12复合索引和分段查询；再做同进程站点切换/取消/FPS/RSS；随后为非空旧 MESH v1/v2 建立独立只读 Adapter；最后再决定正式维护迁移或新技术 PoC。

## 2. 交付状态矩阵

| 交付项 | 状态 | 说明 |
| --- | --- | --- |
| 多局点实际运行 | `PASS` | hzdt-09、宁波12、hzl10 均使用真实 Electron |
| 三窗口内容视口 | `PASS` | 1309×780、1600×900、1920×1080 已采样 |
| 首屏/Backend/Renderer 启动 | `PASS` | 三局点 interactive 约 4 s |
| 站点作用域隔离 | `PASS` | 修复并完成三局点 API/页面回归 |
| 同进程长时 Site 切换 | `NOT VERIFIED` | 本轮使用独立运行根，未执行持久切换压力 |
| AC Mesh-Link 真实服务层 | `PASS` | 三局点规模与来源门禁已验证 |
| 旧 MESH 非空回放 | `BLOCKED` | 版本差异和写入型扫描门禁 |
| FPS/长时滚动/图表更新 | `NOT RUN` | 尚无稳定窗口自动采集 |
| Rust/列式存储 | `DEFER` | 直接 SQLite 瓶颈尚未完成正式 candidate 决策 |

## 3. Git 和数据状态

本轮按用户要求：`Commit: NOT RUN`，`Push: NOT RUN`。保留原有 dirty/untracked 修改，不回收、不覆盖、不提交其他任务文件。

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0/0
```

