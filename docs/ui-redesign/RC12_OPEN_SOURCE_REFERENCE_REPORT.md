# RC-1.2 开源项目对标

本轮读取固定提交的源码，并核对项目公开产品页或文档。项目页面现场交互验收为 `NOT VERIFIED`。NetBox 和 LibreNMS 的演示地址在当前公开页面读取环境中无法访问。

| 项目 | 已核对的源码与交互 | 对旧版 NetConsole 的适用判断 |
| --- | --- | --- |
| Yang-SwitchKit | 窗口把厂商、参数和生成的命令分区，变更模块提供基线、计划、验收和回滚输出。 | 配置采集与下发设计可以沿用预检、预览、验证的顺序。现场执行器及回滚仍待完成。 [窗口源码](https://github.com/Yang-afk825/Yang-SwitchKit/blob/7c1b5a3dd6f186d32f12a39338861f9a5ef7fad6/scg/ui/window.py) · [变更模块](https://github.com/Yang-afk825/Yang-SwitchKit/blob/7c1b5a3dd6f186d32f12a39338861f9a5ef7fad6/scg/changekit.py) |
| eNMS | Service 模型定义执行配置，历史研究核对了 Run、Result 和 ServiceLog。 | 保持任务和逐设备结果可追溯，设备日志按需打开。复杂流程编辑器没有进入本轮实现。 [自动化模型](https://github.com/eNMS-automation/eNMS/blob/2e6042bae8087a3a1de2b6f48426edc3687660ee/eNMS/models/automation.py) · [项目页](https://github.com/eNMS-automation/eNMS) |
| NetBox | 设备详情模板提供按站点返回列表的入口，组件写操作按权限展示。官方设备页定义站点、设备类型与安装位置。 | 基础台账和技术档案保持独立。档案返回当前局点并保留列表上下文的体验还需复验。 [设备模板](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/templates/dcim/device/base.html) · [设备文档](https://netboxlabs.com/docs/netbox/models/dcim/device/) |
| LibreNMS | Sensors 源码具备发现和轮询入口，文档定义传感器读数与门限的关系。 | 采集读数留在原始记录，告警展示使用独立的系统门限。 [传感器源码](https://github.com/librenms/librenms/blob/3c658c301f10e5c97bb57e15851ed4e81002d070/LibreNMS/Modules/Sensors.php) · [健康指标文档](https://docs.librenms.org/Developing/os/Health-Information/) |
| WinSCP | 使用仓库既有研究核对本地和远程文件入口。 | 旧版已有本地受管文件和设备传输的独立路由，操作闭环还需复验。 [既有研究](../phase582/OPEN_SOURCE_PROJECT_MATRIX.md) |

本轮沿用 NetConsole 现有架构和组件，第三方源码、素材及依赖引入为 0。上游现场控制台、日志、历史界面和大表格交互仍需补验证。
