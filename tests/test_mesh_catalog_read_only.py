from __future__ import annotations

from netconsole.core.paths import PathResolver
from netconsole.core.runtime_mode import DataEnvironmentInfo, DataEnvironmentMode
from netconsole.services.rail_transit.mesh_analysis_query_service import (
    MeshAnalysisQueryService,
)


def test_mesh_query_does_not_schedule_catalog_backfill_for_production_root(
    tmp_path,
    monkeypatch,
) -> None:
    paths = PathResolver(data_root=tmp_path)
    monkeypatch.setattr(
        PathResolver,
        "data_environment",
        property(lambda _self: DataEnvironmentInfo(DataEnvironmentMode.PRODUCTION)),
    )

    scheduled = []

    class ForbiddenIndexService:
        def __init__(self, _paths):
            scheduled.append("constructed")

    monkeypatch.setattr(
        "netconsole.services.mesh_catalog_index_service.MeshCatalogIndexService",
        ForbiddenIndexService,
    )

    MeshAnalysisQueryService(paths)._schedule_catalog_backfill("archive-site")

    assert scheduled == []
