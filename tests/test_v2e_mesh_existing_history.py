"""E20: rollback with pre-existing profiles and a real reader transaction."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from netconsole.core.database import Database
from netconsole.core.paths import PathResolver
from netconsole.services.mesh_bundle_import_service import MeshBundleImportService
from netconsole.services.mesh_storage_service import MeshStorageService
from test_mesh_bundle_import_service import VALID_LOG, _zip


@pytest.mark.parametrize("window", ["staging", "after_visible_profile_write"])
def test_existing_reader_and_committed_history_survive_increment_rollback(tmp_path, monkeypatch, window):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    store = MeshStorageService("demo", paths)
    profile = store.create_mr_profile("01-MR-CT")
    service = MeshBundleImportService("demo", paths)

    def approve(name, data):
        archive = tmp_path / name
        _zip(archive, {"01CTmeshlog.log": data})
        with archive.open("rb") as file:
            preview = service.create_preview(archive.name, file, [profile])
        mapping = [{
            "member_id": preview["items"][0]["member_id"],
            "train_number": "01", "role": "CT", "profile_id": profile.mr_id,
        }]
        service.approve_preview(preview["preview_id"], mapping, [profile.mr_id])
        return preview, mapping

    old, old_settings = approve("old.zip", VALID_LOG)
    assert service.import_approved_preview(old["preview_id"], old_settings, job_id="e20-old")["imported_count"] == 1
    newer = VALID_LOG.replace(b"2025/12/03", b"2025/12/04")
    inc, inc_settings = approve("increment.zip", newer)
    original = store.mr_repository(profile).list_source_files()
    old_raw = Path(original[0]["archived_path"])
    old_archive = service._bundle_dir(old["archive_sha256"]) / "source.zip"
    old_archive_before = old_archive.read_bytes()
    path = paths.mesh_mr_db_path("demo", profile.safe_folder_name)
    with closing(Database(path).connect_readonly()) as reader:
        reader.execute("BEGIN")
        sql = "SELECT id, sha256, archived_path FROM source_files ORDER BY id"
        snapshot = [tuple(row) for row in reader.execute(sql)]
        assert len(snapshot) == 1
        with monkeypatch.context() as broken:
            def fail(*args, **kwargs):
                assert [tuple(row) for row in reader.execute(sql)] == snapshot
                assert old_raw.read_bytes() == VALID_LOG
                if window == "after_visible_profile_write":
                    # Old transactions retain their prior snapshot; a newly opened reader
                    # can already observe the individual SQLite publication before ZIP finalization.
                    with closing(Database(path).connect_readonly()) as fresh:
                        assert len(list(fresh.execute(sql))) == 2
                raise OSError("e20 synthetic phase fault")

            stage = "_import_staging_profiles" if window == "staging" else "_finalize_archive"
            broken.setattr(service, stage, fail)
            with pytest.raises(OSError, match="synthetic phase fault"):
                service.import_approved_preview(inc["preview_id"], inc_settings, job_id="e20-fail")

        assert [tuple(row) for row in reader.execute(sql)] == snapshot
        assert store.mr_repository(profile).list_source_files() == original
        assert store.catalog.get_profile(profile.mr_id).source_file_count == 1
        assert service.is_archived(old["archive_sha256"]) and not service.is_archived(inc["archive_sha256"])
        assert old_archive.read_bytes() == old_archive_before
        assert old_raw.read_bytes() == VALID_LOG
        reader.commit()

    result = service.import_approved_preview(inc["preview_id"], inc_settings, job_id="e20-retry")
    assert result["imported_count"] == 1
    assert sorted(Path(row["archived_path"]).read_bytes() for row in store.mr_repository(profile).list_source_files()) == sorted((VALID_LOG, newer))
    assert service.import_approved_preview(inc["preview_id"], inc_settings, job_id="e20-repeat")["imported_count"] == 0
