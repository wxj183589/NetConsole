import io
import zipfile

import pytest

from scripts.dev.raw_evidence_archive_poc import (
    CODECS,
    build_archive,
    find_segments,
    fixture_evidence,
    publish_segment,
    rebuild_index,
    restore_evidence,
)


@pytest.mark.parametrize("codec", CODECS)
def test_five_sources_restore_byte_for_byte(codec):
    evidence = fixture_evidence()
    assert restore_evidence(build_archive(evidence, codec)) == evidence


def test_restore_rejects_truncated_package():
    package = build_archive(fixture_evidence(), "deflate")
    with pytest.raises(zipfile.BadZipFile):
        restore_evidence(package[:-22])


def test_restore_rejects_payload_change_even_with_valid_zip_crc():
    package = build_archive(fixture_evidence(), "deflate")
    changed = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(package)) as source,
        zipfile.ZipFile(changed, "w") as target,
    ):
        for name in source.namelist():
            contents = source.read(name)
            target.writestr(name, contents.replace(b"link-state=up", b"link-state=xx"))
    with pytest.raises(ValueError, match="checksum mismatch"):
        restore_evidence(changed.getvalue())


def test_restore_rejects_unexpected_archive_paths():
    package = io.BytesIO(build_archive(fixture_evidence(), "deflate"))
    with zipfile.ZipFile(package, "a") as archive:
        archive.writestr("../outside", b"invalid")
    with pytest.raises(ValueError, match="unexpected"):
        restore_evidence(package.getvalue())


def test_restart_replays_atomic_publication_and_queries_site_source_time(tmp_path):
    evidence = fixture_evidence()
    package = build_archive(evidence, "deflate", site="A", started=10, ended=20)
    assert package == build_archive(evidence, "deflate", site="A", started=10, ended=20)
    first = publish_segment(tmp_path, package)
    assert publish_segment(tmp_path, package) == first
    adjacent = publish_segment(
        tmp_path, build_archive(evidence, "deflate", site="A", started=20, ended=30)
    )
    publish_segment(
        tmp_path, build_archive(evidence, "deflate", site="B", started=10, ended=20)
    )
    (tmp_path / "interrupted.part").write_bytes(package[:100])

    # Simulate a process ending after publishing the packages, before indexing.
    assert not (tmp_path / "archive_index.sqlite3").exists()
    assert rebuild_index(tmp_path) == rebuild_index(tmp_path) == 15
    assert find_segments(tmp_path, "A", "ground", 19, 20) == [first]
    assert find_segments(tmp_path, "A", "ground", 20, 21) == [adjacent]
    assert find_segments(tmp_path, "A", "mr", 19, 21) == [first, adjacent]
    assert not find_segments(tmp_path, "C", "mesh", 10, 30)
    assert restore_evidence((tmp_path / f"{first}.zip").read_bytes()) == evidence
    assert (tmp_path / "interrupted.part").read_bytes() == package[:100]


def test_failed_replay_retains_last_valid_index(tmp_path):
    package = build_archive(fixture_evidence(), "deflate")
    digest = publish_segment(tmp_path, package)
    assert rebuild_index(tmp_path) == 5
    (tmp_path / "unexpected.zip").write_bytes(package[:100])
    with pytest.raises(ValueError, match="published segment checksum mismatch"):
        rebuild_index(tmp_path)
    assert find_segments(tmp_path, "fixture", "mesh", 0, 1) == [digest]
