"""Use the registered Trackside Worker and real AC parsing with synthetic CLI."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import wraps
from pathlib import Path

import pytest

from netconsole.services import h3c_ac_collect_service as h3c
from netconsole.services.ac.ap_group_snapshot import _path as group_path, save_ap_group_attempt
from threading import Event, local

from netconsole.repositories.ac_repository import AcRepository
from netconsole.repositories.device_repository import DeviceRepository
from tests.test_v2e_trackside_optical_first_write import (
    AC_HOST, AC_ID, SITE, _SimulatedCli, _client, _run, _setup, collector,
)


@pytest.mark.parametrize("newer_outcome", ["published", "transaction_failed", "invalid_inventory"])
def test_older_registered_ac_refresh_cannot_republish_resource_group(tmp_path, monkeypatch, newer_outcome):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    work = local()
    entering_old_write, release_old = Event(), Event()
    old_branch = collector._collect_fit_ap_optical_subtasks
    previous_raw_writer = h3c._write_raw_files
    old_command = _SimulatedCli.send_command
    old_ac = collector.collect_h3c_ac_resources
    raw = {}

    @wraps(old_branch)
    def branch(*args, **kwargs):
        work.task = kwargs.get("task_id")
        try:
            return old_branch(*args, **kwargs)
        finally:
            work.task = None

    @wraps(previous_raw_writer)
    def write_raw(log_file, commands_file, device, *args, **kwargs):
        value = previous_raw_writer(log_file, commands_file, device, *args, **kwargs)
        if (
            str(device.device_uuid) == AC_ID and getattr(work, "task", None) == "e16-ac-old"
            and log_file.parent.parent.name == "ac" and not entering_old_write.is_set()
        ):
            entering_old_write.set()
            assert release_old.wait(25), "new task did not finish"
        return value

    @wraps(old_ac)
    def collect(*args, **kwargs):
        result = old_ac(*args, **kwargs)
        raw[work.task] = Path(result.raw_log_path)
        return result

    def command(self, text, **kwargs):
        reply = old_command(self, text, **kwargs)
        if self.host == AC_HOST and text == "display wlan ap all":
            job = getattr(work, "task", None)
            if job == "e16-ac-new" and newer_outcome == "invalid_inventory":
                return "Unparseable AP inventory response"
            name = {"e16-ac-old": "TRACK-OLD", "e16-ac-new": "TRACK-NEW"}.get(job, "TRACK-BASE")
            return reply.replace(" TRACK ", f" {name} ")
        return reply

    monkeypatch.setattr(collector, "_collect_fit_ap_optical_subtasks", branch)
    monkeypatch.setattr(h3c, "_write_raw_files", write_raw)
    monkeypatch.setattr(collector, "collect_h3c_ac_resources", collect)
    monkeypatch.setattr(_SimulatedCli, "send_command", command)
    expected = "TRACK-NEW" if newer_outcome == "published" else "TRACK-BASE"
    _run(paths, db, "ac-baseline")
    original_group = group_path(paths, SITE, AC_ID).read_bytes()
    if newer_outcome == "transaction_failed":
        with closing(db.connect()) as conn, conn:
            conn.execute("""
                CREATE TRIGGER fail_new_ac_resource_publication BEFORE UPDATE ON trackside_ac_resource_publications
                WHEN NEW.task_id='e16-ac-new' AND NEW.state='published'
                BEGIN SELECT RAISE(ABORT, 'synthetic AC publication failure'); END
            """)
    with ThreadPoolExecutor(max_workers=2) as executor:
        older = executor.submit(_run, paths, db, "ac-old")
        try:
            assert entering_old_write.wait(12)
            newer = executor.submit(_run, paths, db, "ac-new")
            new_result = newer.result(timeout=20)
            new_receipt, = new_result["ac_resource_publications"]
            assert new_receipt["state"] == ("published" if newer_outcome == "published" else "failed")
            new_row, = AcRepository(db).list_fit_ap_resources_with_metadata(AC_ID)
            assert new_row["group_name"] == expected
            if newer_outcome != "invalid_inventory":
                assert "TRACK-NEW" in raw["e16-ac-new"].read_text(encoding="utf-8")
            else:
                assert "Unparseable AP inventory response" in raw["e16-ac-new"].read_text(encoding="utf-8")
        finally:
            release_old.set()
        old_result = older.result(timeout=20)
    old_receipt, = old_result["ac_resource_publications"]
    assert old_result["status"] == "FAILED" and old_receipt["state"] == "superseded"
    assert old_receipt["generation"] < new_receipt["generation"]
    assert "TRACK-OLD" in raw["e16-ac-old"].read_text(encoding="utf-8")
    after, = AcRepository(db).list_fit_ap_resources_with_metadata(AC_ID)
    assert after["group_name"] == expected
    after_group = group_path(paths, SITE, AC_ID).read_bytes()
    assert b"TRACK-OLD" not in after_group
    if newer_outcome != "published":
        assert after_group == original_group

    with _client(paths, tmp_path) as client:
        response = client.get("/api/rail-transit/infrastructure/ap-resources", params={
            "site_id": SITE, "ap_group": expected,
        })
        assert response.status_code == 200, response.text
        row, = response.json()["items"]
        assert row["ap_group_name"] == expected


def test_ac_summary_does_not_show_unpublished_group_as_current_after_restart(tmp_path, monkeypatch):
    from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository

    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    command = _SimulatedCli.send_command
    project = TracksideSwitchPublicationRepository.project_current
    publications = TracksideSwitchPublicationRepository(db, stream="ac_resources")
    group_name = "TRACK-BASE"

    def sends(self, text, **kwargs):
        reply = command(self, text, **kwargs)
        return reply.replace(" TRACK ", f" {group_name} ") if self.host == AC_HOST and text == "display wlan ap all" else reply

    monkeypatch.setattr(_SimulatedCli, "send_command", sends)
    _run(paths, db, "ac-base-before-restart")
    sidecar = group_path(paths, SITE, AC_ID)
    before = sidecar.read_bytes()
    assert b"TRACK-BASE" in before
    old_revision = publications.latest_published_revision(SITE, AC_ID)
    assert old_revision is not None
    old_ap, = AcRepository(db).list_fit_ap_resources(AC_ID)
    ap_id = str(old_ap["ap_uuid"])
    AcRepository(db).upsert_fit_ap_detail({
        "ap_uuid": ap_id, "ac_device_uuid": AC_ID, "ap_group_name": "TRACK-BASE",
        "software_version": "historical-details-still-readable",
    })
    group_name = "TRACK-NEW"

    class InterruptedBeforeDerivedPublication(BaseException):
        pass

    def interrupt(self, attempt, *args, **kwargs):
        if self._table == "trackside_ac_resource_publications":
            raise InterruptedBeforeDerivedPublication()
        return project(self, attempt, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(TracksideSwitchPublicationRepository, "project_current", interrupt)
        with pytest.raises(InterruptedBeforeDerivedPublication):
            _run(paths, db, "ac-committed-before-restart")
    with closing(db.connect_readonly()) as conn:
        status = conn.execute(
            "SELECT state FROM trackside_ac_resource_publications WHERE task_id=?",
            ("e16-ac-committed-before-restart",),
        ).fetchone()
    assert status[0] == "published"
    row, = AcRepository(db).list_fit_ap_resources_with_metadata(AC_ID)
    assert row["group_name"] == "TRACK-NEW"
    assert sidecar.read_bytes() == before

    with _client(paths, tmp_path) as client:
        trackside = client.get("/api/rail-transit/infrastructure/ap-resources", params={
            "site_id": SITE, "ap_group": "TRACK-NEW",
        })
        assert trackside.status_code == 200, trackside.text
        [row] = trackside.json()["items"]
        assert row["ap_group_name"] == "TRACK-NEW"
        independent = client.get("/api/ac-management/summary", params={"site_id": SITE})
        assert independent.status_code == 200, independent.text
        groups = next(ac["ap_groups"] for ac in independent.json()["acs"] if ac["id"] == AC_ID)
        assert groups["status"] == "UNAVAILABLE" and "待恢复" in groups["message"]
        assert groups["groups"] == []
        filtered = client.get("/api/ac-management/aps", params={
            "site_id": SITE, "ac_id": AC_ID, "ap_group": "TRACK-BASE",
        })
        assert filtered.status_code == 200 and filtered.json()["items"] == []

        def independent_ap_groups():
            listing = client.get("/api/ac-management/aps", params={"site_id": SITE, "ac_id": AC_ID})
            details = client.get(f"/api/ac-management/aps/{ap_id}", params={"site_id": SITE})
            assert listing.status_code == details.status_code == 200
            [listed] = listing.json()["items"]
            detail = details.json()["detail"]
            assert listed["id"] == ap_id
            assert detail["software_version"] == "historical-details-still-readable"
            return listed.get("ap_group_name", ""), detail.get("ap_group_name") or ""

        assert independent_ap_groups() == ("", "")
        ac = DeviceRepository(db).get_by_uuid(AC_ID)
        assert ac is not None
        refresh = h3c.collect_h3c_fit_ap_resources(ac, SITE, repository=AcRepository(db), paths=paths)
        assert refresh.success
        restored = sidecar.read_bytes()
        assert b"TRACK-NEW" in restored and b"TRACK-BASE" not in restored
        assert publications.latest_published_revision(SITE, AC_ID) != old_revision
        save_ap_group_attempt(
            paths, SITE, AC_ID, "2099-01-01T00:00:00Z", "SUCCESS", "old independent refresh",
            None, inventory_output="unexpected-old", resource_revision=old_revision,
        )
        assert sidecar.read_bytes() == restored
        independent = client.get("/api/ac-management/summary", params={"site_id": SITE})
        assert independent.status_code == 200, independent.text
        groups = next(ac["ap_groups"] for ac in independent.json()["acs"] if ac["id"] == AC_ID)
        assert [group["name"] for group in groups["groups"]] == ["TRACK-NEW"]
        assert independent_ap_groups() == ("TRACK-NEW", "TRACK-NEW")

        revision = publications.latest_published_revision(SITE, AC_ID)
        assert revision is not None
        save_ap_group_attempt(
            paths, SITE, AC_ID, "2099-01-01T00:00:00Z", "EMPTY", "confirmed empty",
            "Total number of AP groups: 0", resource_revision=revision,
        )
        independent = client.get("/api/ac-management/summary", params={"site_id": SITE})
        groups = next(ac["ap_groups"] for ac in independent.json()["acs"] if ac["id"] == AC_ID)
        assert groups["status"] == "EMPTY" and groups["groups"] == []
        assert independent_ap_groups() == ("", "")


def test_malformed_group_sidecar_does_not_break_page_or_refresh(tmp_path, monkeypatch):
    import json

    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    _run(paths, db, "ac-before-corrupt-projection")
    sidecar = group_path(paths, SITE, AC_ID)
    value = json.loads(sidecar.read_bytes())
    original = value.copy()
    value.update(status="BAD_STATUS", attempted_at=[], collected_at=42)
    sidecar.write_text(json.dumps(value), encoding="utf-8")

    def groups(client):
        response = client.get("/api/ac-management/summary", params={"site_id": SITE})
        assert response.status_code == 200, response.text
        return next(ac["ap_groups"] for ac in response.json()["acs"] if ac["id"] == AC_ID)

    with _client(paths, tmp_path) as client:
        unavailable = groups(client)
        assert unavailable["status"] == "UNAVAILABLE"
        assert "待恢复" in unavailable["message"]
        assert unavailable["groups"] == []
        # The published AC resources do not depend on the private group sidecar.
        inventory = client.get("/api/rail-transit/infrastructure/ap-resources", params={
            "site_id": SITE, "ap_group": "TRACK",
        })
        assert inventory.status_code == 200, inventory.text
        [row] = inventory.json()["items"]
        assert row["ap_group_name"] == "TRACK"
        ac = DeviceRepository(db).get_by_uuid(AC_ID)
        assert ac is not None
        assert h3c.collect_h3c_fit_ap_resources(ac, SITE, repository=AcRepository(db), paths=paths).success
        recovered = groups(client)
        assert [group["name"] for group in recovered["groups"]] == ["TRACK"]
        assert json.loads(sidecar.read_bytes())["resource_run_uuid"] == original["resource_run_uuid"]


def test_ac_group_filter_and_row_labels_use_one_generation(tmp_path, monkeypatch):
    from netconsole.repositories.trackside_switch_publication import TracksideSwitchPublicationRepository
    from netconsole.services.ac import query_service

    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    _run(paths, db, "ac-before-query-race")
    publications = TracksideSwitchPublicationRepository(db, stream="ac_resources")
    revision = publications.latest_published_revision(SITE, AC_ID)
    assert revision is not None
    command = _SimulatedCli.send_command

    def new_group(self, text, **kwargs):
        reply = command(self, text, **kwargs)
        return reply.replace(" TRACK ", " TRACK-NEW ") if self.host == AC_HOST and text == "display wlan ap all" else reply

    monkeypatch.setattr(_SimulatedCli, "send_command", new_group)
    service_class = query_service.AcManagementQueryService
    original_filter = service_class._filter_ap_group
    interrupted = False

    def publish_after_filter(self, *args, **kwargs):
        nonlocal interrupted
        answer = original_filter(self, *args, **kwargs)
        if not interrupted:
            interrupted = True
            receipt, = _run(paths, db, "ac-during-query-race")["ac_resource_publications"]
            assert receipt["state"] == "published"
            new_revision = publications.latest_published_revision(SITE, AC_ID)
            assert new_revision is not None and new_revision[0] > revision[0]
        return answer

    monkeypatch.setattr(service_class, "_filter_ap_group", publish_after_filter)
    with _client(paths, tmp_path) as client:
        endpoint = "/api/ac-management/aps"
        response = client.get(endpoint, params={"site_id": SITE, "ac_id": AC_ID, "ap_group": "TRACK"})
        assert response.status_code == 200
        assert interrupted
        [row] = response.json()["items"]
        assert row["ap_group_name"] == "TRACK"
        old = client.get(endpoint, params={"site_id": SITE, "ac_id": AC_ID, "ap_group": "TRACK"})
        new = client.get(endpoint, params={"site_id": SITE, "ac_id": AC_ID, "ap_group": "TRACK-NEW"})
        assert old.status_code == new.status_code == 200
        assert old.json()["items"] == []
        [row] = new.json()["items"]
        assert row["ap_group_name"] == "TRACK-NEW"


def test_legacy_verbose_group_fallback_requires_no_explicit_empty(tmp_path, monkeypatch):
    paths, db, _ = _setup(tmp_path, monkeypatch, count=1)
    _run(paths, db, "seed-then-simulate-legacy")
    sidecar = group_path(paths, SITE, AC_ID)
    sidecar.unlink()
    with closing(db.connect()) as conn, conn:
        # Make the synthetic station a legacy copy with no publication ledger.
        conn.execute("DROP TABLE trackside_ac_resource_publications")
    old_ap, = AcRepository(db).list_fit_ap_resources(AC_ID)
    ap_id = str(old_ap["ap_uuid"])
    AcRepository(db).upsert_fit_ap_detail({
        "ap_uuid": ap_id, "ac_device_uuid": AC_ID, "ap_group_name": "LEGACY-VERBOSE",
    })

    with _client(paths, tmp_path) as client:
        def groups():
            listed = client.get("/api/ac-management/aps", params={"site_id": SITE, "ac_id": AC_ID})
            detail = client.get(f"/api/ac-management/aps/{ap_id}", params={"site_id": SITE})
            assert listed.status_code == detail.status_code == 200
            [row] = listed.json()["items"]
            return row.get("ap_group_name", ""), detail.json()["detail"].get("ap_group_name", "")

        assert groups() == ("LEGACY-VERBOSE", "LEGACY-VERBOSE")
        save_ap_group_attempt(
            paths, SITE, AC_ID, "2099-01-01T00:00:00Z", "EMPTY", "confirmed empty",
            "Total number of AP groups: 0",
        )
        assert groups() == ("", "")
