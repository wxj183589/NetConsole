import importlib.util
import sys
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "dev" / "nc_storage_v2_poc.py"


def load_module():
    spec = importlib.util.spec_from_file_location("nc_storage_v2_poc", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_synthetic_storage_poc_keeps_sqlite_and_raw_rows_in_sync(tmp_path):
    module = load_module()
    samples = module.make_samples(120)
    sqlite_path = tmp_path / "fixture.sqlite"
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    module.build_sqlite(sqlite_path, samples)
    manifest = module.build_raw(raw_dir, samples, segment_size=30)
    start = samples[0].timestamp
    end = samples[-1].timestamp
    assert module.sqlite_query(sqlite_path, start, end, 500)[0] == module.raw_query(raw_dir, manifest, start, end, 500)[0]


def test_poc_has_no_real_data_root_literals_as_runtime_targets():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "D:\\NetConsoleData" not in source
    assert "D:\\NetConsoleData-dev" not in source
