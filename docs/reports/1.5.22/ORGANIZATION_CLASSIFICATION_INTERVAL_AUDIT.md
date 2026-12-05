# 组织分类与站间区间迁移审计

日期：2026-12-05

局点：`hzdt-09`

数据 Authority：`D:\NetConsoleData-dev`

执行范围：车辆段/停车场分类、站间区间读取模型、两条旧设备站点关系迁移

## 修改前组织树

```text
杭州地铁9号线
├── 站间区间 0
│   └── 待配置（UI 空状态，被误当成工程节点语义）
└── 车辆段与停车场 4
    ├── 车辆段
    ├── 停车场
    ├── 四堡停车场
    └── 昌达车辆段
```

## 节点与引用审计

| 旧节点 | 稳定 node_uid | 类型 | 来源 | 父节点 | 设备站点字段引用 | AP 工程引用 | 迁移目标 |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| 车辆段 | `660b7cba-f280-5cbf-bf3a-22a6c796ba5c` | `depot` | `device_station_field`，来源值 `922-车辆段` | 无 | 1 | 0 | 昌达车辆段 |
| 停车场 | `35f4584a-67b1-5400-8555-83232f03a428` | `parking_yard` | `device_station_field`，来源值 `923-停车场` | 无 | 1 | 0 | 四堡停车场 |
| 昌达车辆段 | `973f483f-7736-5a96-8852-609c3ef2e02d` | `depot` | `legacy_ap_derived`，44 个 `DEPOT` AP | 无 | 0 | 44 条区域事实 | 保留 |
| 四堡停车场 | `5ec0cf5e-7af8-5275-b301-b3d2263e78b2` | `parking_yard` | `legacy_ap_derived`，25 个 `PARKING_YARD` AP | 无 | 0 | 25 条区域事实 | 保留 |

`device_groups` 中不存在名为“车辆段”或“停车场”的设备分组；两条通用名记录实际来自旧 `devices.station/station_id`，因此未按名称直接删除。迁移使用已审计的源/目标稳定 ID、相同节点类型、唯一目标区域事实和依赖预检结果。

## 迁移结果

迁移前先在单库 candidate 上执行同一事务路径，两项预检均为 `REQUIRES_MERGE`，且依赖仅为各自一条 `device_station_field`。随后通过组织 Application Service 对真实开发数据执行两次显式确认合并：

| 设备 | 原 station_id | 新 station_id | 新工程节点 | 工程链接 |
| --- | --- | --- | --- | --- |
| `922-车辆段` | `station:7ebcc5a88838` | `station:f6c18104cdee` | 昌达车辆段 | 已建立 |
| `923-停车场` | `station:b9736a90b50e` | `station:28e6c04378be` | 四堡停车场 | 已建立 |

源基础节点及当前工程节点已按既有“合并节点”事务收口；稳定身份快照、`merged_into`、关系历史和请求审计均保留。没有根据名称修改其他记录。

## 修改后组织树

```text
杭州地铁9号线
├── 站间区间 0
│   └── 暂无已配置工程对象（空状态，不是节点）
├── 车辆段 1
│   └── 昌达车辆段
└── 停车场 1
    └── 四堡停车场
```

分类数量从当前节点动态计算，不再存在“车辆段与停车场”合并分类。

## 区间关系审计

当前真实开发库状态：

- 正线正式车站：28；稳定 `node_uid` 与 901—930 的主线顺序可用，922/923 已确认不是正线车站；
- 正式 `__base_section__`：0；
- AP `section_id`：0；AP `section_name`：0；
- `rail_infra_ap_assignment`：0；
- 车站中心里程：当前资料为空，不能据此生成已确认区间；
- 特殊区域 AP：69，其中昌达车辆段 44、四堡停车场 25；保持特殊区域语义，不映射为普通站间区间。

因此本次没有伪造 27 个区间名称，也没有创建“待配置”区间对象。代码模型已增加：

1. 一个物理区间使用稳定 `interval_uid`；
2. 上行和下行方向段共享该 ID，并互换起终点；
3. 小里程端车站引用 `large_mileage_interval_uid`，大里程端引用 `small_mileage_interval_uid`；
4. 只有完整、互为反向的正式 `between_stations + mainline` 方向段投影为组织区间；
5. 特殊区域继续通过 `engineering_area_type` 与车站设施配置读取。

## 数据影响

```text
PRODUCTION_DATA_MODIFIED=0
DATABASES_REMOVED=0
DEV_REAL_DATA_MODIFIED=1
DEV_REAL_DATA_MERGED_NODES=2
DEV_REAL_DATA_REASSIGNED_DEVICES=2
TRACKSIDE_AP_ROWS_BEFORE=479
TRACKSIDE_AP_ROWS_AFTER=479
AP_SECTION_REFERENCES_BEFORE=0
AP_SECTION_REFERENCES_AFTER=0
```

未复制完整数据根，未同步 Production → Dev，未修改 AP 身份、LLDP 接入、FIT-AP Current 或生产数据。

## 真实 Electron 验收

使用当前源码 Electron、`--real-dev`、`D:\NetConsoleData-dev` 与 `hzdt-09` 启动；启动器确认 `SiteDataMode=READ_ONLY`、`CollectionMode=DISABLED`、`PlaybackMode=ENABLED`。CDP 将 Renderer 视口设为 1920×1080。

验收结果：

- 页面路由：`/rail-transit/infrastructure`；
- API：200；Renderer 控制台错误：0；横向溢出：0 px；
- 控制中心 2、正线车站 28、站间区间 0、车辆段 1、停车场 1、车载设备 10；
- 不存在“车辆段与停车场”文本；不存在名为“待配置”的树节点；
- 区间空状态为“暂无已配置工程对象”；
- 昌达车辆段下可读取 `922-车辆段` 交换机，四堡停车场 API 投影包含 `923-停车场` 交换机。

证据：

- 修改前截图：`D:\study\NetConsole-Workspace\reports\tests\organization-station-affiliation-20261205\02-station-workspace-1920x1080.png`；
- 修改后完整树：`D:\study\NetConsole-Workspace\reports\tests\organization-classification-interval-20261205\organization-after-categories-1920x1080.png`；
- 车辆段设备关系：`D:\study\NetConsole-Workspace\reports\tests\organization-classification-interval-20261205\depot-device-link-1920x1080.png`；
- 结构化结果：`D:\study\NetConsole-Workspace\reports\tests\organization-classification-interval-20261205\electron-acceptance.json`。

验收结束后 Electron、Vite 与 CDP 监听端口均已释放。
