"""E19 failure windows for the unchanged ordinary MESH Worker."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from netconsole.core.paths import PathResolver
from netconsole.services import mesh_bundle_import_service as bundle
from netconsole.services.mesh_storage_service import MeshStorageService
from test_mesh_bundle_import_service import VALID_LOG, _zip


@pytest.mark.parametrize(("fault_window", "expected"), [
    ("extracted_member", "MEMBER_HASH_MISMATCH"),
    ("final_zip_stage", "ARCHIVE_HASH_MISMATCH"),
])
def test_staged_corruption_is_rejected_and_approved_input_can_retry(tmp_path, monkeypatch, fault_window, expected):
    paths = PathResolver(app_root=tmp_path, data_root=tmp_path)
    storage = MeshStorageService("demo", paths)
    profile = storage.create_mr_profile("01-MR-CT")
    upload = tmp_path / "synthetic.zip"
    _zip(upload, {"01CTmeshlog.log": VALID_LOG})
    archive_sha = hashlib.sha256(upload.read_bytes()).hexdigest()
    service = bundle.MeshBundleImportService("demo", paths)
    with upload.open("rb") as source:
        preview = service.create_preview(upload.name, source, [profile])
    approval = [{
        "member_id": preview["items"][0]["member_id"], "train_number": "01",
        "role": "CT", "profile_id": profile.mr_id,
    }]
    service.approve_preview(preview["preview_id"], approval, [profile.mr_id])
    _, preview_zip, _, manifest = service.load_preview(preview["preview_id"])
    assert manifest.archive_sha256 == archive_sha

    def flip_private_copy(path):
        content = path.read_bytes()
        path.write_bytes(bytes([content[0] ^ 1]) + content[1:])

    with monkeypatch.context() as scope:
        if fault_window == "extracted_member":
            native = bundle._copy_limited

            def corrupt_extract(source, target, maximum):
                size = native(source, target, maximum)
                flip_private_copy(target)
                assert target.stat().st_size == size
                return size

            scope.setattr(bundle, "_copy_limited", corrupt_extract)
        else:
            native = bundle.shutil.copy2

            def corrupt_archive(source, target, *args, **kwargs):
                copied = native(source, target, *args, **kwargs)
                if Path(source) == preview_zip and Path(target).name == "source.zip":
                    flip_private_copy(Path(target))
                    assert Path(target).stat().st_size == upload.stat().st_size
                return copied

            scope.setattr(bundle.shutil, "copy2", corrupt_archive)
        with pytest.raises(bundle.MeshBundleImportError) as exc:
            service.import_approved_preview(preview["preview_id"], approval, job_id="e19-fault")
        assert exc.value.code == expected

    assert storage.catalog.get_profile(profile.mr_id).source_file_count == 0
    assert not storage.mr_repository(profile).list_source_files()
    assert not list(paths.mesh_mr_raw_dir("demo", profile.safe_folder_name).rglob("*.log"))
    assert not service.is_archived(archive_sha)
    assert not [p for p in service._transaction_root().iterdir() if p.name.startswith((".extract-", ".e19-"))]
    assert preview_zip.read_bytes() == upload.read_bytes()

    retry = service.import_approved_preview(preview["preview_id"], approval, job_id="e19-retry")
    assert retry["imported_count"] == 1 and not retry["idempotent"]
    stored = storage.mr_repository(profile).list_source_files()
    assert len(stored) == 1 and Path(stored[0]["archived_path"]).read_bytes() == VALID_LOG
    assert (service._bundle_dir(archive_sha) / "source.zip").read_bytes() == upload.read_bytes()
    repeated = service.import_approved_preview(preview["preview_id"], approval, job_id="e19-repeated")
    assert repeated["idempotent"] and repeated["imported_count"] == 0
    assert len(storage.mr_repository(profile).list_source_files()) == 1
