# 邻居发现、归属与无线状态

Netdisco 固定提交 `dc0ddcac`。后台 Discover::Neighbors 在 SNMP reader 不能建立时返回 defer，成功时解析端口邻居，再按 IP 和可用 remote ID 去重排队。关闭发现的分支会清理邻居列，含手工字段的处理尤其需要按本地业务重新审视。NetConsole 已确认的手工归属不能因停采、空响应或一次失败被清空。[邻居处理](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/Worker/Plugin/Discover/Neighbors.pm)

Macsuck 以 VLAN、端口、MAC 分层组织转发表；Arpnip 单独处理三层地址。Node 与 DevicePort 分别表示节点观察及端口事实，Web 中邻居详情与队列分别查询。AP 的精确 MAC、SN、接口、交换机、AC、组及站点的证据粒度不同。同一 MAC 在上联端口和接入端口都可被观察，候选不唯一时应保留冲突细节。[FDB](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/Worker/Plugin/Macsuck/Nodes.pm) · [ARP](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/Worker/Plugin/Arpnip/Nodes.pm) · [节点](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/DB/Result/Node.pm) · [端口](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/DB/Result/DevicePort.pm) · [邻居页](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/Web/Plugin/Device/Neighbors.pm) · [队列 API](https://github.com/netdisco/netdisco/blob/dc0ddcacddf06b3cf2505337b0d3746125757b52/lib/App/Netdisco/Web/API/Queue.pm)

## OpenWISP 的分组与状态

审阅 controller `674532f8`、monitoring `1f86a123`。Django 设备、配置和设备组是不同对象，组有独立管理表单和 API 路由。连接任务按设备判断已有活动更新，处理超时并写入失败输出；监控有单独后台任务和状态展示页。NetConsole 可以用设备标识、观测时间和来源来表达 AC 服务关系及成员变化，保留原人工工程归属。[设备](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/config/base/device.py) · [配置](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/config/base/config.py) · [分组](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/config/base/device_group.py) · [API](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/config/api/urls.py) · [配置任务](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/connection/tasks.py) · [组管理页](https://github.com/openwisp/openwisp-controller/blob/674532f882ccdf916fcd12a4f85af57b728036c7/openwisp_controller/config/templates/admin/device_group/change_form.html) · [监控任务](https://github.com/openwisp/openwisp-monitoring/blob/1f86a1235ab17927ad6b3362b6797f8f974cdf9e/openwisp_monitoring/device/tasks.py) · [监控详情](https://github.com/openwisp/openwisp-monitoring/blob/1f86a1235ab17927ad6b3362b6797f8f974cdf9e/openwisp_monitoring/device/templates/admin/monitoring/device/change_form.html)

| 观测 | NetConsole 的处理依据 |
| --- | --- |
| 站内交换机 + 唯一端口 + 精确 AP 身份 | 保存发现时间、来源和接口后，按项目规则补充首次发现 |
| 多 AC 同时报告相同序列号 | 按 AC 分别维护服务观测，再按已有多 AC 业务规则展示 |
| 轮询失败、设备离线 | 最近一次成功观测和已确认关系分别保留；显示最近尝试失败 |
| AP 改名、迁移或重新上线 | 以身份关联历史，重查成员关系并记录来源冲突 |

OpenWISP 的配置发布、设备注册与监控界面属于其控制器环境。H3C 的成员、上线状态、远程登录能力要分别由 AC 的真实返回和 AP 的协议连接验证。[无线验收](WIRELESS_ACCEPTANCE.md) · [轨旁 AP 验收](TRACKSIDE_AP_ACCEPTANCE.md)
