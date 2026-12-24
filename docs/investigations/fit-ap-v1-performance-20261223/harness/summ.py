import json, sys, sqlite3, zlib
from pathlib import Path

def summarize(run_dir: str, label: str) -> None:
    r = json.load(open(f'{run_dir}/result-{label}.json'))
    print(run_dir.split('/')[-2] if run_dir.count('/') > 1 else run_dir, label, 'wall', r.get('wall_s'), r.get('status'), 'cancel', r.get('cancel'), 'rest_max_ms', r.get('rest_get_ms_max'))
    print(' ws', r.get('ws'))
    print(' server', r.get('server')); print(' workers', r.get('workers'))
    print(' site', r['artifacts']['site_dir'], r.get('raw'))
    for k, v in r['artifacts'].get('dbs', {}).items():
        print(' ', k, {kk: vv for kk, vv in v.items() if kk != 'phases'})
    print(' fake', r.get('fake'))
    c = sqlite3.connect(f'{run_dir}/data/sites/demo/db/tasks.db')
    b = c.execute('select blob_codec, content_blob from task_result_blobs').fetchone() if 'content_blob' in [x[1] for x in c.execute('pragma table_info(task_result_blobs)')] else None
    row = c.execute('select * from task_result_blobs').fetchone()
    if row:
        data = next(x for x in row if isinstance(x, bytes))
        d = json.loads(zlib.decompress(data))
        d = d.get('result', d)
        keys = ['status', 'fit_ap_total', 'fit_ap_optical_success_count', 'fit_ap_optical_failed_count', 'fit_ap_resource_failed_count', 'switch_success_count', 'switch_failed_count', 'failed_count', 'skipped_count', 'failure_reason_counts']
        print(' result', {k: d.get(k) for k in keys}, 'bytes', len(zlib.decompress(data)))
        for f in d.get('failures') or []:
            if f.get('target_type') == 'AC':
                print('  AC failure:', f.get('message'))

if __name__ == '__main__':
    summarize(sys.argv[1], sys.argv[2])
