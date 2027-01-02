import pytest

from netconsole.models.mesh_log_models import mesh_metric_mapping
from netconsole.services.mesh_analysis_report import _normalize_link_row
from netconsole.services.mesh_link_detail_export import (
    LINK_DETAIL_COLUMNS,
    LINK_DETAIL_EXPORT_COLUMNS,
    _collect_link_stats,
    _new_export_stats,
    link_detail_export_row_values,
)
from netconsole.services.mesh_quality_analysis import normalize_samples


def test_explicit_mapping_identity_and_null_values():
    value = {"a": 0, "b": None, "c": "中文"}
    assert mesh_metric_mapping(value) is value
    assert mesh_metric_mapping('{"a":0,"b":null,"c":"中文"}') == value


@pytest.mark.parametrize("value", [None, "", "{bad}", "[]", "false", "0", "null", ["a"], 7])
def test_non_objects_or_malformed_json_are_absent(value):
    assert mesh_metric_mapping(value) == {}


@pytest.mark.parametrize("metrics,expected", [
    ('{"local_rssi_db":0}', 0), ({"local_rssi_db":25}, 25), ("broken", None), ("[]", None)
])
def test_report_export_and_quality_keep_zero_and_absence_separate(metrics, expected):
    row = {"metrics_json": metrics}
    assert normalize_samples([row])[0]["mr_rssi"] == expected
    assert _normalize_link_row(row)["mr_rssi"] == expected
    values = link_detail_export_row_values(row)
    assert LINK_DETAIL_COLUMNS is LINK_DETAIL_EXPORT_COLUMNS
    assert len(values) == len(LINK_DETAIL_COLUMNS)
    index = [key for _, key in LINK_DETAIL_COLUMNS].index("local_rssi_db")
    assert values[index] == expected
    stats = _new_export_stats()
    _collect_link_stats(stats, row, values)
    assert stats["mr_rssi_values"] == ([] if expected is None else [expected])
