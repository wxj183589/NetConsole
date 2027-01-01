"""D30: explicit-case lifecycle regression from existing nc-v2 fixtures.
Source tests use simulated adapters and isolated data only. No device I/O,
production stores, Electron GUI, or claim of formal Product acceptance.
"""
from __future__ import annotations
import hashlib,json,os,pathlib,subprocess,sys,uuid,xml.etree.ElementTree as ET

BASE="d6042340c5e1164765ee2ff3b2db423ce50831e4"
ROOT=pathlib.Path(__file__).resolve().parents[3]
EVIDENCE=pathlib.Path(r"D:\NetConsoleData-vlab\reports\dot-rd-assets-20270101")
FIXTURE_PATH="tests/test_v2f_ground_stop_and_archive.py"
FIXTURE_SHA256="17ede28eda537cab7124364bba14fa140628d87d0d280dcdc2cad516057214d0"
SELECTORS={
 "tests/test_v2_collection_engine.py":[
  "test_stop_mid_receive_still_commits_completed_response",
  "test_sink_failure_stops_next_command_and_never_parses_unconfirmed_bytes",
  "test_resource_pressure_holds_new_capture_but_never_drops_a_received_response",
 ],
 "tests/test_v2_collection_scheduler.py":[
  "test_scheduler_constructor_rolls_back_started_workers_when_later_start_fails",
  "test_scheduler_caps_workers_and_rejects_duplicate_device",
  "test_scheduler_cancels_queued_and_running_jobs_cooperatively",
  "test_scheduler_shutdown_stops_admission_and_waits_for_running_drain",
  "test_native_unconfirmed_owner_parks_device_dependency_and_raw_until_exact_confirmed_exit",
  "test_catalog_exclusive_capture_keeps_independent_work_waiting_until_proven_exit",
  "test_cancel_owned_never_cancels_other_or_reused_scheduler_ticket",
  "test_immediate_mixed_ticket_waits_outside_admission_and_never_overtakes_external_barrier",
 ],
 "tests/test_v2_fixed_grant_cross_source_scheduler.py":["test_shared_catalog_budget_isolated_source_stop_and_global_close"],
 "tests/test_v2f_ground_stop_and_archive.py":[
  "test_actual_managed_dual_stop_drains_two_sources_and_never_reopens_their_sealed_generations",
  "test_managed_dual_stop_during_lifespan_exit_retains_only_confirmed_raw",
  "test_delayed_stop_does_not_reopen_a_run_that_finished_archiving",
  "test_cold_recovery_between_run_end_and_normal_stop_receipt_keeps_drain_result",
 ],
}
def git(*args):
    return subprocess.check_output(["git","--no-optional-locks","-C",str(ROOT),*args],text=True).strip()
def require(ok,message):
    if not ok:raise ValueError(message)
def safe_dir(path):
    require(path.resolve(strict=True)==path and path.is_dir(),"unsafe output directory")
    for q in (path,*path.parents):
        require(not q.is_symlink() and not (getattr(q.lstat(),"st_file_attributes",0)&0x400),"reparse/symlink not allowed")
    return path
def source_guard():
    require(git("merge-base",BASE,"HEAD")==BASE,"not based on fixed source")
    changes=git("diff","--name-only",BASE,"--","src","tests").splitlines()
    dirty=git("status","--porcelain","--","src","tests").splitlines()
    require(not changes or changes==[FIXTURE_PATH],"unexpected source/test delta")
    require(all(len(line.split(maxsplit=1))==2 and line.split(maxsplit=1)[1]==FIXTURE_PATH for line in dirty),"unexpected dirty source/test path")
    if changes:
        actual=hashlib.sha256((ROOT/FIXTURE_PATH).read_bytes().replace(b"\r\n",b"\n")).hexdigest()
        require(actual==FIXTURE_SHA256,"fixture correction bytes differ")
    return "ALIGNED_TEST_CLOCK_ONLY" if changes else "EXACT_MAINLINE"
def main():
    variant=source_guard()
    safe_dir(EVIDENCE)
    out=EVIDENCE/("D30_engine_run_"+uuid.uuid4().hex[:12]);out.mkdir()
    env=dict(os.environ,NETCONSOLE_RUNTIME_MODE="test",NETCONSOLE_ALLOW_PRODUCTION_WRITE="0",NETCONSOLE_DEV_REAL_DATA="0",NETCONSOLE_COLLECTION_MODE="disabled",PYTHONPATH=str(ROOT/"src"),PYTHONDONTWRITEBYTECODE="1",GIT_OPTIONAL_LOCKS="0")
    for key in ("NETCONSOLE_DATA_ROOT","NETCONSOLE_STORAGE_MODE","NETCONSOLE_ACTIVE_SITE_ID","NETCONSOLE_V2_REPOSITORY_ROOT","NETCONSOLE_V2_SITE_UUID","NETCONSOLE_PROJECT_ROOT"):
        env.pop(key,None)
    nodes=[path+"::"+name for path,names in SELECTORS.items() for name in names]
    report=out/"pytest.xml"; args=[sys.executable,"-B","-m","pytest","-q","-ra","-p","no:cacheprovider","--junitxml="+str(report),*nodes]
    with (out/"pytest.log").open("xb") as log:
        proc=subprocess.run(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=240)
    results=[]
    if report.exists():
        for case in ET.parse(report).getroot().iter("testcase"):
            status=next((s.upper() for s in ("failure","error","skipped") if case.find(s) is not None),"PASS")
            results.append({"class":case.attrib.get("classname"),"name":case.attrib.get("name"),"status":status,"seconds":case.attrib.get("time")})
    require(source_guard()==variant,"test modified source or fixture")
    summary={"base_sha":BASE,"variant":variant,"fixture_sha256_lf":FIXTURE_SHA256 if variant!="EXACT_MAINLINE" else None,"scope":"EXISTING_TEST_FIXTURES/NO_DEVICE_IO; Ground fixture uses isolated historical Shadow and legacy service, not formal Product acceptance","nodes":nodes,"returncode":proc.returncode,"cases":results,"log_sha256":hashlib.sha256((out/"pytest.log").read_bytes()).hexdigest(),"xml_sha256":hashlib.sha256(report.read_bytes()).hexdigest() if report.exists() else None,"status":"PASS" if proc.returncode==0 and results and all(x["status"]=="PASS" for x in results) else "FAIL_OR_NOT_VERIFIED","limits":["No actual Windows GUI/product writer or installed formal Ground/native integration proof","No true field data or devices","No production data root used"]}
    (out/"summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary)); print("PRIVATE_RUN",out)
    # A skipped platform-specific case remains explicitly NOT VERIFIED, never PASS.
    return 0 if summary["status"]=="PASS" else 1
if __name__=="__main__":raise SystemExit(main())
