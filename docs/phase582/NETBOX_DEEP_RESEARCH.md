# NetBox 设备、组织与变更审计

固定提交 `04bdbf46`。Device 持有站点、位置、型号等对象引用，Site 和 Location 单独维护。Interface 属于设备，Cable 通过端点表达实体连接，详情模板可导航到相关对象。[Device](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/models/devices.py) · [Site 与 Location](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/models/sites.py) · [接口](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/models/device_components.py) · [连线](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/models/cables.py) · [设备详情](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/templates/dcim/device.html)

| 轨道交通用例 | 可借鉴的模型 | 验收问题 |
| --- | --- | --- |
| 线路、控制中心、车站与车辆段 | 使用现有业务对象 ID，在站内识别交换机及接口后关联 AP | 相似站名、同名端口能否保持独立？ |
| FIT-AP 更换 IP、迁移或由多个 AC 服务 | 分别记录身份、工程归属和 AC 服务关系；地址和 VLAN 有独立实体 | 换 IP 或换 AC 后能否查到历史？ |
| 人工归属和采集证据 | 对比前后属性，保留对象、时间、操作者和变更来源 | 失败轮询能否保留原人工记录？ |

ObjectChange 存有 prechange_data 和 postchange_data，并根据动作生成结构化差异。这适用于工程资料审计。原始设备配置差异、传感器采集时间各自由对应数据源提供。[ObjectChange](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/core/models/change_logging.py) · [地址](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/ipam/models/ip.py) · [VLAN](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/ipam/models/vlans.py)

Django/DRF 的 DCIM 路由注册设备、接口等资源，后台 Job 携带状态与结果，自定义字段和插件有独立注册接口。NetConsole 保留现有工程组织、AC Repository、轨旁关联和档案页；配置备份及 LLDP/MAC 采集不能从 NetBox 的静态资产表推断。[DCIM API](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/api/urls.py) · [Job](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/core/models/jobs.py) · [自定义字段](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/extras/models/customfields.py) · [插件注册](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/netbox/plugins/registration.py) · [依赖](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/base_requirements.txt)

本轮服务关系与归属验证见[无线验收](WIRELESS_ACCEPTANCE.md)和[轨旁验收](TRACKSIDE_AP_ACCEPTANCE.md)。
