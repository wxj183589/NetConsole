import json, sys, glob
for f in glob.glob(sys.argv[1] + '/sql-*.json'):
    d = json.load(open(f))
    st = d['statements']
    total = sum(v[1] for v in st.values())
    if total < 1e6:
        continue
    print(f"pid {d['pid']} process_rchar={d['process_rchar']/1e9:.2f}GB sql_rchar={total/1e9:.2f}GB statements={len(st)}")
    for k, (n, b, t) in sorted(st.items(), key=lambda kv: -kv[1][1])[:12]:
        print(f"  {b/1e9:8.3f}GB {n:7d}x {t:7.2f}s  {k[:150]}")
    print('  by time:')
    for k, (n, b, t) in sorted(st.items(), key=lambda kv: -kv[1][2])[:8]:
        print(f"  {b/1e9:8.3f}GB {n:7d}x {t:7.2f}s  {k[:150]}")
