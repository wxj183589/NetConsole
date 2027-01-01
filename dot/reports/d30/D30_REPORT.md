# D30｜独立 FIT-AP 四库跨域身份契约补验
2027-01-01，ROG 原生 Windows，Python 3.13 / SQLite 3.50.4。
候选固定 4c7118075be278383bf4151310f551c70549f787；D29 父提交 0bbf7e265772edb41871c967e557460268d8b65a；对照正式 nc-v2 d6042340c5e1164765ee2ff3b2db423ce50831e4。D30 仅在独立分支新增测试工具、聚合证据及报告，没有重行 D29 的真实拓扑导入，没有修改生产代码、Schema、正式数据库、其他工作树或主线。
## 新增测试结果
使用候选原生 TEST initializer 和 D29 已有工具、D23 独立冷读 verifier；全新合成局点使用2 AC、1普通交换机、3独立AP，两个AP与普通设备同数字ID，并使用测试保留地址（192.0.2.*）、合成光衰及合成收据，不是实际现场数据。
- 正向冷读：12种非空引用，共33条，比对四个闭合库字节、表哈希及外键；实际全 PASS。涵盖 AP–AC、Radio/WLAN父链、Dynamic optical Current 的 AP/AC 复合引用和 collector/address、Tasks执行主体+观测对象和 exact session、History原主体+receipt。
- 原生SQL拒绝 9/9：Radio/WLAN错误父键，重复子资源键，活动AP所归属AC退役/删除，AP直接删除，AP指向交换机，以及两个错误History receipt。AP退役不会影响同号AC，savepoint回滚保持数据原样。
- 5个独立跨库负例（每例新建独立闭合副本）：Dynamic错误AC、普通交换机数字ID冒充AP、错误采集地址；Tasks错误AC、History错误AC。候选局部SQLite integrity/FK检查仍为OK；D23独立 snapshot 模式在没有预期行摘要的情况下，均由实际跨库引用核验拒绝，5/5，不能只依赖数据库内部完整性。原positive字节不变。
- 原始现场输入未读取，未进行真实光衰/RF/Radio/WLAN/Raw/Facts验证。实际Product采集、正式writer保护、Windows/Electron、现场设备、G2仍 NOT VERIFIED。
## 交付价值及建议
该工具补齐 D29 中 NOT_EXERCISED 的 Dynamic Current、子资源、跨库绑定和独立错误归属测试。它证实跨 SQLite 文件只能依靠类型化应用引用检查；局部库接受5个不合法组合不等于已确认Product漏洞，因为当前候选未装配正式写入口。ROG应在正式writer接线时复用这些负例，确保错AC、错ID、错地址、错任务/收据在正式写之前拒绝。保留原生数据体系，不增加全局身份登记或平行Schema。
## 复现
在同机明确固定候选/父D29、干净源码与同SHA D23工具、独立工作树的前提下：
```powershell
$env:PYTHONPATH="$PWD\src"
$env:PYTHONDONTWRITEBYTECODE='1'
$env:GIT_OPTIONAL_LOCKS='0'
py -3.13 -B dot/reports/d30/D30_cross_store_contract.py
```
本轮退出0。聚合证据见D30_RESULT.json。每次创建唯一TEST目录及VLAB隔离新目录，没有覆盖旧结果。5个负例各自单独克隆正向闭合DB；其中 synthetic DB 不上传。D29受管只读原生Codex审查单独进行，不能将其当作ROG主控正式合入授权。No NC-LowIO VM operations.
