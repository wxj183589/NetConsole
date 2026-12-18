# D02｜设备概览 V2 Static 只读候选

现有设备概览 GET 只迁移响应顶层 `name`；默认及撤销后继续用旧版。设备 UUID、地址、分组、动态事实、任务别名、工程信息和其他接口继续取旧版权威。启用仅限 canonical TEST 根、禁用现场采集、拒绝生产写、现有 V2 foundation 仓库。另固定配置 `NETCONSOLE_V2_STATIC_OVERVIEW_{PRODUCT_SITE,DIRECTORY,AUTHORITY_UUID,INCARNATION_UUID}`；四项全删并重启即可回退。请求不得选择权威。

读同一份稳定局点和物理目录选择并核对持久 Registry。请求所用旧查询固定在这一物理局点。只认旧设备整数和 canonical UUID 与 V2 Static 的完整域一致，当前名称还须与同一发行方未退役的 Foundation 基线完全相等；本地改名、错站、错设备、错发行方、错代次、退役均不回退。没有旧设备则仍为 404。隔离、安全或存储检验失效为 503；身份或权威不匹配为 409。没有尝试整站切换或不同 UUID 的猜测式映射。
