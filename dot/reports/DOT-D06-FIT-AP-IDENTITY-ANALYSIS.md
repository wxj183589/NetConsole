# D06｜FIT-AP DHCP改址与身份边界

**本轮 20261231-165032；复用首轮20261231-162451资产清单、已提取隔离库及少量目标副本，无全盘复扫。**

## 1. 局点数量纠正
第一轮实证重新核对：hzdt-09=97，hzl10=639，用户本轮列项顺序相反。目录和对应现场包共享变化记录，不加倍。

| 来源 | 历史行 | 有效前后IP对 | 变化对 | 不同AP引用 | MAC与SN相同 | 历史多MAC同IP候选 |
| --- | --- | --- | --- | --- | --- | --- |
| E09-directory | 1064 | 550 | 97 | 97 | 97 | 95 |
| E09-archive | 1253 | 734 | 97 | 97 | 97 | 95 |
| E10-directory | 3800 | 3482 | 639 | 639 | 639 | 621 |
| E10-archive | 4750 | 4430 | 639 | 639 | 639 | 621 |

736个来源内不同AP引用的关系证据：每个地址变化对的previous_state_json/state_json均有相同合法规范MAC、非空SN一致，未见成对MAC/SN冲突；支持同设备改址，不支持换机。用户明确FIT-AP通过DHCP；历史表没有DHCP租约协议、生效/结束时间，不能推断实际租期。devices主备管理地址角色与FIT-AP DHCP不同，不能因填值就断言配置类型。

## 2. 地址复用、时序和缺失
两个包在前态+当前态+现有资源观察中分别95/621个地址对应多个合法MAC。仅按changed_at明确时点的state_json观测，两个包均没有同IP不同MAC记录。因此这是跨设备复用候选，而非竞争/同时冲突或已证明的时序复用；不能按IP去重或认定替换。

| 来源 | 前状态空 | 前IP缺/无效、后有效 | 后IP缺/无效、前有效 | 双IP缺/无效 | 两IP有效 |
| --- | --- | --- | --- | --- | --- |
| E09-directory | 494 | 493 | 1 | 20 | 550 |
| E09-archive | 494 | 493 | 1 | 25 | 734 |
| E10-directory | 11 | 309 | 1 | 8 | 3482 |
| E10-archive | 11 | 310 | 1 | 9 | 4430 |

前态空和前后IP缺失是重叠口径，不能相加。没有前后有效记录则无法判断，不强行归入新增/退役。

## 3. AC归属与位置
当前AC/FIT-AP资源683/950行，身份投影关联AC AP引用683/950。站点和点位码同时存在的投影只有30/29行；在此有限集合内未见同站点、点位码、方向关联多个MAC。无可证实的换机时序样本，不能推断换机；新MAC/SN独立整数身份，受控继承原物理位置和位置名称，不要求同IP。AC归属变化不能自动认定物理设备替换。

## 4. 代表证据
| 来源 | 历史记录匿名SHA-256 | AP匿名引用 | 分类 |
| --- | --- | --- | --- |
| E09-archive | 51ecbce52307695fa67e9e5e5b7f6c6fd55ec7b4839ec4df05836662043399de | 6b37e524bf97b848425651f4b125d678187f412af3f4218d7de73f17151fec49 | same_mac_and_serial |
| E09-archive | 82fd7573898f6c9ac06f22bc62b7ebb702ed62b10e8049f7268dbb419bedfc13 | 1ddac1ec6bfba113db0efac70404b7707fe2575dfabfbe201479478f7f8a5e87 | same_mac_and_serial |
| E09-archive | c2b6015ca9ad5f83837216c6048589f25ef97a7d711a2d7dfa214f2722874aa1 | 64c5bfa5f00c40211036dce617a7790134837d19e47f05fd75f43972a0412a36 | same_mac_and_serial |
| E09-archive | 78df065f512737459b13333db263522cef6ddd98e2f4fbe43f4fadbdd1fe3d50 | 1d57be4795fe1904b3a2f7bb9a78367775c89eaadcf83643eda9566085614e8c | same_mac_and_serial |
| E10-archive | 3533e3f87baa4e1763397ddd9e4d10c70c6976d0fdec65b0af8d3a82408d5abe | 3a0537a857daaf1a057870bc18414fc25883b45f8aa58bee0ce4416eb9a82212 | same_mac_and_serial |
| E10-archive | 49b0912b29ccd5a15c59ee701bfc1bc9cc0516f0a8fc563c8d1e435bb51a950a | 19c950ec9da1fe1dfc6fc6700ae501ab4a5dc54433eb26ab453e98476cbcddf2 | same_mac_and_serial |
| E10-archive | 19003e84481cabb735502d28b1116f5af373434d4c2e07ec08f641a5db17d9f9 | a6402e2516411e6ff9eb9adeaa81d9baed89bb9531d941dd14ddc22684205d34 | same_mac_and_serial |
| E10-archive | 0de5b8b5017fe8255e95061dd3dfb450d1cf4373c82e53fc7e6a594b2caf903e | 95d14a457f52284ace383f316509d0e4c65c54c4abe69b96e4c01ef909fb449b | same_mac_and_serial |

## 5. V2复验目标
同AP改址历史读回、新地址独立有效；跨设备同IP不串线；无MAC/SN或无前态保持未知；按真实换机事件证实位置继承。杭9主/备117/83，杭10 76/0，备用地址可选。未执行V2 owner验证。

## 可复核证据（本机VLAB，禁止上传原始资产）
- DOT-SECOND-ROUND-EVIDENCE-CORRECTED-20261231-165032.json SHA-256 3fb6f74d1cece38f0b6be63e3289778996933313ec207ed16ea090e2f6dfadf0
- DOT-SECOND-ROUND-RAW-RESOLVED-20261231-165032.json SHA-256 c14c4a56bb69d104207e10f17ca34451bf73a9223cec9360c26705d7ab6616e6
- DOT-SECOND-ROUND-RAW-IP-VERIFY-20261231-165032.json SHA-256 07bc03964339ce94123fa038a4cc8cdf56cc801c907ded56a3eaf159f91fc338
- DOT-SECOND-ROUND-TIME-HEADER-20261231-165032.json SHA-256 e7e962da60358504bf68b242523dfd7ad6c2aa2a82c1ccd4fed5e04cf3215c64
- DOT-SECOND-ROUND-CLOCK-SIGN-20261231-165032.json SHA-256 7ad9e8a7288f53b16407337d3e9efa3b7e9dcfc602845dc881444695e5119ad4

所有源保持只读；仅聚合、字段结构、匿名记录哈希。尚未执行V2重放/四库验收。
