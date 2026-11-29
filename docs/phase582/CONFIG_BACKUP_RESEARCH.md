# rConfig 与 Oxidized 的配置档案

| 读写路径 | rConfig @ bdf09d46 | Oxidized @ 9ca3bc45 |
| --- | --- | --- |
| 设备与适配器 | Device 模型保存设备关联，DownloadConfigNowJob 将即时采集交给后端作业 | Node 绑定输入、设备型号和输出；Comware Model 处理提示符、回显裁剪和敏感值 |
| 运行与调度 | Laravel Console Kernel 加载调度，页面请求与采集作业分离 | Ruby worker 管理待运行节点和在途 jobs，使用模型进行采集 |
| 版本来源 | ConfigVersionCompareService 检查文件有效性、读取前一版本、规范化比较文本、计算 hash；排除规则消除所有差异可沿用版本号 | Git 输出按节点路径取 revision 列表；get_version 精确读取指定 OID，get_diff 限定该节点路径 |
| 查看与搜索 | Vue 比较页通过选择配置条件组合查询、渲染结果；配置查询键与人类可读设备名应独立 | 输入与 Git 历史在核心实现，交互页面和 HTTP API 位于独立 oxidized-web 包；本轮核心源码仅验证历史查询接口 |
| 发现与拓扑 | 审阅的配置采集 Job 聚焦命令与设备 | Comware 按型号采配置；这两条链均不承担轨旁 MAC 或 LLDP 自动归属 |

rConfig 依据。[设备](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Models/Device.php) · [配置模型](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Models/Config.php) · [采集 Job](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Jobs/DownloadConfigNowJob.php) · [调度](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Console/Kernel.php) · [版本比较](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/app/Services/ConfigCompare/ConfigVersionCompareService.php) · [比较页](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/resources/js/pages/Configs/ConfigCompare.vue) · [API](https://github.com/rconfig/rconfig/blob/bdf09d464a7f91990897623e2a057d81d1f6779b/routes/api.php)

Oxidized 依据。[Node](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/node.rb) · [Worker](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/worker.rb) · [Jobs](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/jobs.rb) · [Comware 接口](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/model/comware.rb) · [SSH 输入](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/input/ssh.rb) · [Git 版本与差异](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/lib/oxidized/output/git.rb) · [Web 与依赖边界](https://github.com/ytti/oxidized/blob/9ca3bc45322db62270038e2f821373da28bf2f2c/oxidized.gemspec)

NetConsole 的 ConfigSnapshotRepository 已有 device_uuid、时间、类型、hash、错误及文件引用。可以使用原有存储实现设备范围过滤、稳定分页和两版本 diff。采集失败留下失败记录；空输出、命令拒绝、配置下发前后状态均须分别判定。避免用归一化后的比较文本替换原始业务证据。版本、错误与导出的实测结果见[设备档案验收](DEVICE_ARCHIVE_ACCEPTANCE.md)。
