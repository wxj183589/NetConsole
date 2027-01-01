"""Measure the same injected 40 x 180ms boundary after the D33 candidate."""
from pathlib import Path
from runpy import run_path
from time import perf_counter, sleep
import json

setup_pending = run_path(str(Path(__file__).resolve().parents[3] / 'tests/test_v2_ac_resource_batch_drain_boundary.py'))['setup_pending']


def measure(success):
    owner, batch, readers = setup_pending(40)
    for reader in readers:
        item = reader.return_value
        def read(item=item):
            sleep(.18)
            if success:
                return item
            raise PermissionError('synthetic unavailable evidence')
        reader.side_effect = read
    start = perf_counter()
    assert batch.recover(batch._group)
    explicit = perf_counter()-start
    assert sum(reader.call_count for reader in readers) == 1
    start = perf_counter()
    owner.request_shutdown()
    shutdown = perf_counter()-start
    start = perf_counter()
    assert owner.shutdown_drained
    poll = perf_counter()-start
    assert sum(reader.call_count for reader in readers) == 1
    assert len(batch._observed_readback) == (39 if success else 40)
    return {'rows':40, 'injected_seconds_per_read':.18, 'success':success,
            'explicit_seconds':round(explicit,6), 'explicit_reads':1,
            'shutdown_seconds':round(shutdown,6), 'shutdown_reads':0,
            'poll_seconds':round(poll,6), 'poll_reads':0,
            'pending':len(batch._observed_readback)}


if __name__ == '__main__':
    for success in (True, False):
        print(json.dumps(measure(success)))
