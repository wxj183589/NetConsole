"""A real native command, copied SQLite/Raw, manifest-pinned HTTP and no false live identity."""
from contextlib import closing, contextmanager, ExitStack
from hashlib import sha256
import shutil
import sqlite3
from threading import Event
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from netconsole.backend.v2_persistent_copy_catalog import open_v2_stopped_copy_catalog
from netconsole.repositories import v2_integer_site_copy_read as copy_read
from netconsole.repositories.v2_persistent_catalog import _ReadOnlySite
from netconsole.repositories.v2_persistent_collection_tasks import CollectionAdmission, transition_collection_task, finish_collection_task
from test_v2_integer_site_copy_read import _directory_rows,_manifest,_wire,_SyntheticNative,_DESTINATION_VOLUME,_DESTINATION_FILE
from test_v2_persistent_mr_mesh_link import native_mr, mesh as mr_mesh  # noqa: F401
from test_v2_persistent_ac_mesh_link import native_ac, mesh as ac_mesh, _capture  # noqa: F401

_PATH="/api/v2/integer/history-index/copied-mesh-observations"


@pytest.mark.parametrize("operation",["MR_MESH_LINK","AC_MESH_LINK"])
def test_manifest_pinned_copy_mesh_history_exact_command_and_original_bytes(tmp_path,monkeypatch,request,operation):
    if operation=="MR_MESH_LINK":
        site,slot,raw,receipt,_,confirm=request.getfixturevalue("native_mr")
        target=slot.target.device_id
        expected=2
        table="mr_mesh_link_observations"
    else:
        site,slot,raw,receipt,_,host=request.getfixturevalue("native_ac")
        target=slot.target.ac_id
        expected=1
        table="ac_mesh_link_observations"
    # These shared lower-level Raw projection fixtures leave Task ownership
    # to the caller, just as the actual finite runtime does. Exercise its
    # production transition/finish functions, never fabricate terminal rows.
    view=_ReadOnlySite(site.directory,site.site_id,Event())
    admission=CollectionAdmission(site.site_id,11,12,operation,slot.target.source.source_id,
        slot.target.source.generation_id,target,slot.target.address_id,"BACKUP")
    transition_collection_task(view,admission,expected="DISPATCH_CLAIMED",state="RUNNING")
    if operation=="MR_MESH_LINK":
        assert mr_mesh.project_mr_mesh(confirm())==expected
    else:
        assert ac_mesh.publish_ac_mesh(_capture(slot,host),stop=Event())==expected
    with closing(site._open("history")) as db:
        stamp,locator,receipt_sha,raw_id,receipt_id=db.execute(
            "SELECT observed_at_ns,raw_locator,raw_receipt_sha256,raw_file_id,receipt_file_id "
            "FROM collection_history_index WHERE task_id=11").fetchone()
    finish_collection_task(view,admission,outcome="OBSERVED",fact_count=expected,raw_receipt_sha256=receipt_sha,
        raw_file_id=raw_id,receipt_file_id=receipt_id,raw_locator=locator,observed_at_ns=stamp)

    # An old native observation remains historical after the source has
    # enrolled a later generation. The independent copy does not pretend
    # to own or represent that current collector.
    assert site.enroll_source_generation(slot.target.source.source_id)>slot.target.source.generation_id
    original=_directory_rows(site.directory)
    copied=tmp_path/"independent-copy"
    shutil.copytree(site.directory,copied)
    manifest=_manifest(site.directory);manifest["site_id"]=site.site_id
    encoded=_wire(manifest)
    enrollment=copy_read.TrustedStoppedSiteCopyEnrollment(
        copied,site.site_id,_DESTINATION_VOLUME,_DESTINATION_FILE,sha256(encoded).hexdigest(),
    )
    native=_SyntheticNative()
    @contextmanager
    def pin(directory):
        assert directory==copied
        with ExitStack() as held:
            yield SimpleNamespace(canonical_root=directory,volume_id=_DESTINATION_VOLUME,file_id=_DESTINATION_FILE,
                api=native,acl=SimpleNamespace(check=lambda handle,protected:None),held=held)

    headers={"x-netconsole-session":"x"*32}
    query={"site_id":str(site.site_id),"requested_launch_id":"b"*32,"operation":operation,
           "device_id":str(target),"address_id":str(slot.target.address_id),"role":"BACKUP",
           "from_ns":str(stamp-1),"before_ns":str(stamp+1),"limit":1}
    with open_v2_stopped_copy_catalog(enrollment,encoded,session_token="x"*32,launch_id="b"*32,pin_destination=pin) as app:
        with TestClient(app,headers=headers) as client:
            response=client.get(_PATH,params=query)
            assert response.status_code==200,response.text
            page=response.json()
            assert page["manifest_sha256"]==sha256(encoded).hexdigest()
            assert page["evidence"]=="MANIFEST_BOUND_COPIED_NATIVE_TASKS_RAW_FACTS_RECONCILED"
            assert page["coverage"]=="COPIED_NATIVE_OBSERVED_COMMANDS_ONLY"
            assert page["has_more"] is False and page["next_cursor"] is None
            assert len(page["items"])==1
            row=page["items"][0]
            assert row["origin"]=="COPIED_NATIVE_CAPTURE" and row["observation_semantics"]=="OBSERVATION_ONLY"
            assert str(row["task_id"])=="11" and str(row["session_id"])=="12"
            assert row["source_id"]==slot.target.source.source_id and row["generation_id"]==slot.target.source.generation_id
            assert row["device_id"]==target and row["address_id"]==slot.target.address_id and row["historical_role"]=="BACKUP"
            assert row["raw_sha256"]==sha256(raw.read_bytes()).hexdigest()
            assert row["raw_receipt_sha256"]==sha256(receipt.read_bytes()).hexdigest()
            assert len(row["observations"])==expected
            assert client.get(_PATH,params={**query,"role":"PRIMARY"}).status_code==403
            assert client.get(_PATH,params={**query,"requested_launch_id":"c"*32}).status_code==409
            assert client.get(_PATH,params={**query,"after_ns":str(stamp),"after_task_id":"11"}).json()["items"]==[]
            assert client.get(_PATH,params={**query,"after_ns":str(stamp),"after_task_id":"999"}).status_code==400
            assert client.post(_PATH,json=query).status_code==405
    # The native fixture reported original Raw/receipt IDs r/i; the copied
    # native seam returned unrelated 11 IDs. No original identity was claimed.
    assert _directory_rows(copied)==original==_directory_rows(site.directory)

    # Independently supplied canonical manifest only proves file contents;
    # it is not an authorization to invent a matching observation.
    with closing(sqlite3.connect(copied/"history.sqlite3")) as db,db:
        db.execute(f"UPDATE {table} SET peer_name='mismatch'")
    changed={**manifest,"entries":_directory_rows(copied)}
    changed_raw=_wire(changed)
    with pytest.raises(ValueError,match="digest"):
        with open_v2_stopped_copy_catalog(enrollment,encoded,session_token="x"*32,launch_id="b"*32,pin_destination=pin):
            pytest.fail("changed bytes admitted under original manifest")
    checked=copy_read.TrustedStoppedSiteCopyEnrollment(
        copied,site.site_id,_DESTINATION_VOLUME,_DESTINATION_FILE,sha256(changed_raw).hexdigest(),
    )
    with open_v2_stopped_copy_catalog(checked,changed_raw,session_token="x"*32,launch_id="b"*32,pin_destination=pin) as app:
        with TestClient(app,headers=headers) as client:
            assert client.get(_PATH,params=query).status_code==503
    assert _directory_rows(site.directory)==original
