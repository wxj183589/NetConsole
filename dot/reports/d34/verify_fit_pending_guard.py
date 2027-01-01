"""Run the exact recovered negative case outside the pytest reporting hook.

Both trees are isolated fixed Git checkouts; no real DATA/CONTROL is touched.
"""
import pathlib
import runpy
import sys
import traceback
import pytest

if len(sys.argv) != 3 or sys.argv[1] not in ('baseline', 'candidate'):
    raise SystemExit('Usage: verify_fit_pending_guard.py baseline|candidate /path/to/checkout')
kind, root = sys.argv[1], pathlib.Path(sys.argv[2]).resolve()
sys.path.insert(0, str(root / 'src'))
import netconsole.backend.v2_persistent_catalog_child as child
assert pathlib.Path(child.__file__).resolve().is_relative_to(root / 'src')
test = runpy.run_path(str(pathlib.Path(__file__).resolve().parents[3] / 'tests/test_v2_split_ordinary_device_boundary.py'))['test_split_parent_blocks_pending_inside_lease_without_v3_fallback']
print(kind, child.__file__, flush=True)
try:
    with pytest.MonkeyPatch.context() as mp:
        test(mp)
except pytest.fail.Exception as exc:
    frames = [f.name for f in traceback.extract_tb(exc.__traceback__)]
    print(kind, 'FAIL', str(exc), frames, flush=True)
    # pytest 9 adds an outcomes.__call__ frame after the explicit fail.
    assert kind == 'baseline' and (frames[-2:] == ['_serve_split_catalog', 'forbidden']
                                   or frames[-3:] == ['_serve_split_catalog', 'forbidden', '__call__'])
    assert str(exc) == 'blocked split startup must not write, recover, mount or create a listener'
else:
    print(kind, 'PASS', flush=True)
    assert kind == 'candidate', 'baseline must be red'
