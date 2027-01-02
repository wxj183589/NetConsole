from contextlib import closing
from fastapi.testclient import TestClient
from netconsole.backend import v2_persistent_catalog as catalog
from netconsole.repositories import v2_persistent_rail_placement
from test_v2_runtime_metadata_write import admitted  # noqa:F401

def test_rail_table_matches_existing_ids_and_refuses_ambiguous_or_duplicate(admitted, monkeypatch):
    owner=admitted.owner
    with owner.metadata_writer().open(runtime=owner) as w:
        a=w.mutate(lambda s:s.register_organization("A","station",admitted.line))
        b=w.mutate(lambda s:s.register_organization("B","station",admitted.line))
        segment=w.mutate(lambda s:s.register_rail_segment(a,b,"UP"))
        p=w.mutate(lambda s:s.save_device("AP1",kind="fit_ap",org_id=a))
        q=w.mutate(lambda s:s.save_device("AP1",kind="fit_ap",org_id=b))
    path="/api/v2/integer/catalog/rail-placement/import";head="AP名称\tAP组织\tAC名称\t起点站\t终点站\t方向\n"
    text=head+"AP1\tA\t\tA\tB\t上行\nAP1\tB\t\tA\tB\tUP"
    scope={"site_id":"8","requested_launch_id":owner.launch_id};headers={"x-netconsole-session":"a"*32}
    before={f:f.read_bytes() for f in admitted.site.directory.glob("*.sqlite3")}
    effective_from = "2026-12-29T05:00:00.123Z"
    monkeypatch.setattr(v2_persistent_rail_placement, "_assignment_timestamp", lambda: effective_from)
    with catalog.open_v2_persistent_catalog(owner.enrollment,session_token="a"*32,launch_id=owner.launch_id,runtime_admission=owner,live_static_enrollment=owner.live_static_enrollment) as app,TestClient(app) as c:
        invalid=c.post(path+"/preview",params=scope,headers=headers,json={"text":head+"AP1\t\t\tA\tB\tUP\nAP1\tA\t\tB\tA\tUP"}).json()
        assert [x["line"] for x in invalid["errors"]]==[2,3] and invalid["preview_digest"] is None
        good=c.post(path+"/preview",params=scope,headers=headers,json={"text":text}).json()
        assert [(r["device_id"],r["segment_id"]) for r in good["rows"]]==[(p,segment),(q,segment)]
        assert all(f.read_bytes()==raw for f,raw in before.items())
        assert c.post(path,params=scope,headers=headers,json={"text":text,"preview_digest":"0"*64}).status_code==409
        assert all(f.read_bytes() == raw for f, raw in before.items())
        assert not list(admitted.control.glob("fit-ap-segment-periods-before-*"))
        result=c.post(path,params=scope,headers=headers,json={"text":text,"preview_digest":good["preview_digest"]})
        assert result.status_code==200,result.text
        assert c.post(path,params=scope,headers=headers,json={"text":text,"preview_digest":good["preview_digest"]}).status_code==409
    restarted=admitted.admission()
    with restarted.hold_site() as (s,_,__):
        with closing(s._open("static")) as db:
            assert db.execute("SELECT * FROM fit_ap_segments ORDER BY fit_ap_id").fetchall()==[(p,segment),(q,segment)]
            assert db.execute("""SELECT fit_ap_id,segment_id,effective_from,effective_until
                              FROM fit_ap_segment_assignment_periods ORDER BY fit_ap_id""").fetchall() == [
                (p, segment, effective_from, None), (q, segment, effective_from, None),
            ]
            assert db.execute("SELECT count(*) FROM rail_segments").fetchone()==(1,)
            assert db.execute("SELECT count(*) FROM devices").fetchone()==(3,)
    assert all(f.read_bytes()==raw for f,raw in before.items() if f.name!="static.sqlite3")
