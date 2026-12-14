from __future__ import annotations

import json

from netconsole.backend.api.site_scope import same_site_reference
from netconsole.core.paths import PathResolver


def test_same_site_reference_accepts_stable_id_and_physical_directory(tmp_path) -> None:
    paths = PathResolver(app_root=tmp_path / "app", data_root=tmp_path / "data")
    site_root = paths.sites_dir / "宁波地铁12号线"
    site_root.mkdir(parents=True)
    paths.config_dir.mkdir(parents=True)
    (paths.config_dir / "site_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "sites": [
                    {
                        "site_id": "legacy-nb12",
                        "display_name": "宁波地铁12号线",
                        "relative_path": "sites/宁波地铁12号线",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    assert same_site_reference(paths, "legacy-nb12", "宁波地铁12号线")
    assert not same_site_reference(paths, "legacy-nb12", "other-site")
