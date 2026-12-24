# 复现脚本

仅用于性能与稳定性复核：启动真实后端与 Worker，只把 netmiko 传输层替换为假设备。不访问任何网络设备，不读取正式数据根。

限制：在 Linux 上编写（用 `/proc` 采样进程指标，`.sh` 脚本为 POSIX sh）；Windows 上需要改采样部分。

## 环境

项目依赖外加 `httpx`、`websockets`。在仓库根目录执行：

```sh
H=docs/investigations/fit-ap-v1-performance-20261223/harness
export PYTHONPATH="$PWD/src:$PWD/$H"   # harness 目录必须在解释器启动时就在 PYTHONPATH 上
```

数据根必须放在仓库之外，脚本会自行设置 `NETCONSOLE_DATA_ROOT` 与 `NETCONSOLE_RUNTIME_MODE=test`。

## 常用步骤

```sh
python $H/seed_site.py --root /tmp/ncbench/s1000 --aps 1000          # 造局点
python $H/drive.py --root /tmp/ncbench/s1000 --label c20 --concurrency 20 --fresh-copy
python $H/summ.py /tmp/ncbench/s1000/run-c20 c20                     # 汇总
python $H/race_proof.py /tmp/ncbench/s1000                           # N15 确定性复现（修复后应 success=true、index_builds=2）
sh $H/n15_latency.sh /tmp/ncbench/s2000 8 8775                       # N15 命中频率
sh $H/run_slow.sh /tmp/ncbench/s500 20 8773                          # 慢设备场景
python $H/ui_reload_bench.py /tmp/ncbench/s1000/run-c20              # 页面刷新
python $H/snapshot_ab.py /tmp/ncbench/s1000/run-c20                  # N18 对照
python $H/raw_history_bench.py /tmp/ncbench/s100/data \
  /tmp/ncbench/s2000/run-c20/data/sites/demo/files/diagnostic/raw_captures /tmp/ncbench/rawbench   # N08
```

`drive.py` 常用参数：`--env NC_FAKE_...`（见 `fake_device.py` 开头说明）、`--cancel-on-progress N`（N01）、`--src DIR`（用打过补丁的源码副本）。批量失败（N02）：`--env NC_FAKE_FAIL_PCT=100`。SQL 读取量计量：`--env NC_SQLSTATS=DIR`，再用 `python $H/sqltop.py DIR` 查看。

在未修复 N15 的代码上，任意一次运行都可能命中它，表现为 `result-*.json` 中 `ap_max_active` 为 0；重跑即可。`n15_latency.sh` 同时打印失败次数（`race`）与走加锁重建的次数（`locked_rebuild`）。

## 实验补丁对照

```sh
P="$PWD/docs/investigations/fit-ap-v1-performance-20261223/experiment.patch"
mkdir -p /tmp/nc-exp && cp -r src /tmp/nc-exp/ && (cd /tmp/nc-exp && git apply "$P")
cp -r /tmp/ncbench/s1000 /tmp/ncbench/s1000idx
python $H/add_indexes.py /tmp/ncbench/s1000idx/data/sites/demo/db/devices.db
python $H/drive.py --root /tmp/ncbench/s1000idx --label fix --concurrency 20 --fresh-copy --src /tmp/nc-exp/src
python $H/compare_runs.py /tmp/ncbench/s1000/run-c20 /tmp/ncbench/s1000idx/run-fix   # 业务表逐行对比
```
