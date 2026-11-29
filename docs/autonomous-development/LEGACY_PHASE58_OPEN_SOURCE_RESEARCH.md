# Phase 5.8 开源研究

| 项目 | 许可证 | 对应能力和取舍 | 源码及许可证 |
| --- | --- | --- | --- |
| Yang-SwitchKit | CC BY-NC-SA 4.0 | 多厂商离线命令生成。借鉴先填参数、再预览命令的顺序。非商业和相同方式共享条款限制移植。 | [源码](https://github.com/Yang-afk825/Yang-SwitchKit/blob/7c1b5a3dd6f186d32f12a39338861f9a5ef7fad6/scg/ui/window.py) · [许可证](https://github.com/Yang-afk825/Yang-SwitchKit/blob/7c1b5a3dd6f186d32f12a39338861f9a5ef7fad6/LICENSE) |
| NetConsole | GPLv3 | 兼容基线。保留实时、回放路由以及历史重定向。 | [源码](https://github.com/wxj183589/NetConsole/blob/07170064dde986b0d60b4c66519826e6a282f4ba/apps/desktop_renderer/src/router/routes.ts) · [许可证](https://github.com/wxj183589/NetConsole/blob/07170064dde986b0d60b4c66519826e6a282f4ba/LICENSE) |
| NetBox | Apache 2.0 | 档案通过关系视图导航到接口和工程对象。无需引入 Django 和 PostgreSQL。 | [源码](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/netbox/dcim/views.py) · [许可证](https://github.com/netbox-community/netbox/blob/04bdbf464c380d2b4d1dc8d4f9c96fcc26f04981/LICENSE.txt) |
| LibreNMS | GPLv3，部分随附代码例外 | 接口状态和指标组织可供界面参考。维持 NetConsole 现有采集链路。 | [源码](https://github.com/librenms/librenms/blob/4896fc93541032af8a7f03cf665af96514d9ec4c/app/Models/Port.php) · [许可证](https://github.com/librenms/librenms/blob/4896fc93541032af8a7f03cf665af96514d9ec4c/LICENSE.txt) |
| Oxidized | Apache 2.0 | 配置版本、历史读取和差异比较。复用自身快照存储，无需 Ruby 或第二套仓库。 | [源码](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/output/git.rb) · [许可证](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/LICENSE) |
| Tabby | MIT | 分屏焦点管理供控制台交互参考。沿用现有 xterm 组件。 | [源码](https://github.com/Eugeny/tabby/blob/dc72f059410a5dd51bfd9ca40242abc9d04579ec/tabby-core/src/components/splitTab.component.ts) · [许可证](https://github.com/Eugeny/tabby/blob/dc72f059410a5dd51bfd9ca40242abc9d04579ec/LICENSE) |
| WinSCP | GPLv3，图标条款独立 | 文件传输区分本地和远端面板状态。借鉴来源、去向和队列反馈。 | [源码](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/source/forms/ScpCommander.cpp) · [许可证](https://github.com/winscp/winscp/blob/ae30304af38792b378243e52183aad597a34c5b9/license.txt) |

各链接固定到研究提交。本轮代码和依赖来自 NetConsole 现有实现。SecureCRT 和 MobaXterm 属于商业交互参考。
