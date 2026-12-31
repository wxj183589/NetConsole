"""Replay D19 sanitized fixtures only. Does not open a production database or modify source."""
import argparse,hashlib,json,sys,subprocess
from pathlib import Path
ap=argparse.ArgumentParser();ap.add_argument('--source-root',required=True,help='Pinned nc-v2 src directory (4e326890...)');ap.add_argument('--dot-repo',help='Optional Dot checkout containing the previous manifest/fixtures');args=ap.parse_args()
root=Path(__file__).resolve().parent; m=json.loads((root/'D19-GOLDEN-MANIFEST.json').read_text(encoding='utf8'))
sys.path.insert(0,args.source_root)
from netconsole.services.local_network_services import syslog_facts_parser as p
from netconsole.services.local_network_services.v2_syslog_radio_event import classify_verified_syslog_radio_event as classify
from netconsole.parsers.mesh_log_parser import parse_mesh_log_file,MeshLogParser
def h(b):return hashlib.sha256(b).hexdigest()
def checks(b,x):
 f=p._payload_fields(b);q=classify(b,parsed=True)
 for k,v in x.items():
  if k=='header':assert {'reported_hostname':f['reported_hostname'],'reported_time_text':f['reported_time_text'],'device_time_with_offset':p.reported_device_time_with_offset(f['reported_time_text'])}==v
  elif k=='missing_new_peer_mac':assert (q.peer_mac is None)==v
  elif k=='previous_peer_mac_present':assert (q.previous_peer_mac is not None)==v
  else:assert getattr(q,k)==v,k
def actual_mesh(path):
 _,rec,issues=parse_mesh_log_file(path,source_label='DOT-REPLAY')
 zero=list(MeshLogParser().iter_zero_observations(path)); q=(rec or zero)[0]
 out={k:getattr(q,k) for k in ('radio','link_state_raw','link_state','link_count','duration_seconds','metrics','local_noise_dbm','peer_noise_dbm','local_signal_dbm','peer_signal_dbm','expected_duration_seconds','duration_deviation_seconds')}
 out.update({'valid_link_record_count':len(rec),'zero_observation_count':len(zero),'issue_severities':[x.severity for x in issues],'sanitized_peer_mac':q.peer_mac_normalized,'sample_time_text':q.sample_time.isoformat(),'establish_time_text':q.establish_time.isoformat() if q.establish_time else None});return out
g0=g1=legacy=prior=0
for x in m['new_samples']:
 path=root/x['sample_path']; b=path.read_bytes(); assert h(b)==x['sanitized_copy_sha256'],path.name
 if x['grade']=='G0':
  if path.suffix=='.syslog':
   checks(b,x['verified_fields'])
   now=p._verified_parser_projection(b); old=p._verified_parser_projection(b,pre_year=True)
   for layout in (21,22):
    prefix=(31,41,1,21,1,'UDP','192.0.2.9',514,100,len(b),h(b),'a'*64)
    cur=(*prefix,*((p.PARSER,) if layout==22 else ()),*now,1,1,'MAPPED'); prev=(*cur[:-9],*old,*cur[-3:])
    assert p.matches_verified_syslog_fact(prev,cur,verified_payload=b) and p.historical_syslog_fact(prev,cur,verified_payload=b)==prev
    assert not p.matches_verified_syslog_fact(prev,cur) and not p.matches_verified_syslog_fact(prev,cur,verified_payload=b+b'tamper')
    legacy+=1
  elif path.suffix=='.log':assert actual_mesh(path)==x['verified_fields'],path.name
  else:raise AssertionError(path)
  g0+=1
 elif x['grade']=='G1':
  # Verifier checks bytes and manifest observability. Source database validation separate local receipt.
  y=json.loads(b)
  if 'observations' in y:assert y['observations']==x['verified_fields'];assert y['observations']['actual_event_time_relationship']=='UNKNOWN'
  else:
   assert y['parent']['type']=='AC' and len(y['children'])==2
   assert all(z['parent_alias']==y['parent']['alias'] and not z['ordinary_devices_membership'] for z in y['children'])
   assert len({z['alias'] for z in y['children']})==len({z['mac_alias'] for z in y['children']})==len({z['serial_alias'] for z in y['children']})==2
  g1+=1
 else:raise AssertionError(x['grade'])
if args.dot_repo:
 for x in m['retained_existing']:
  b=subprocess.check_output(['git','-C',args.dot_repo,'show',x['git_commit']+':'+x['git_blob_path']]);assert h(b)==x['sha256']
  if x['grade']=='G0':
   exp=dict(x['verified_fields']); exp['header']={'reported_hostname':x['expected_header']['hostname'],'reported_time_text':x['expected_header']['reported_time_text'],'device_time_with_offset':x['expected_header']['device_time_with_offset']};checks(b,exp)
  prior+=1
assert g0==m['counts']['new_G0'] and g1==m['counts']['new_G1']
print(json.dumps({'new_G0_parser_PASS':g0,'new_G1_sanitized_projection_bytes_PASS':g1,'wm_partial_Facts_layout_PASS':legacy,'prior_G0_G1_git_blob_SHA_and_G0_parser_PASS':prior,'Product':'NOT_VERIFIED','G2':0}))
