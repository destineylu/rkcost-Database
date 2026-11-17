"""Credential-free preparation receipt. Does not read or print the Tunnel Token."""
import json
import sqlite3
import stat
import subprocess
import urllib.request
import urllib.error
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path('/volume1/docker/rongke-workbench');PREP=ROOT/'cloudflared'
def inspect(name):
    try:x=json.loads(subprocess.check_output(['docker','inspect',name],stderr=subprocess.DEVNULL))[0]
    except Exception:return None
    return {'name':name,'state':x['State']['Status'],'health':x['State'].get('Health',{}).get('Status'),
            'image_id':x['Image'],'restart_count':x['RestartCount'],'restart_policy':x['HostConfig']['RestartPolicy']['Name'],
            'root_read_only':x['HostConfig']['ReadonlyRootfs'],'ports':x['HostConfig']['PortBindings'],
            'token_in_command_line':any(v=='--token' or v.startswith('--token=') for v in x['Config']['Cmd']),
            'token_in_environment':any(v.startswith('TUNNEL_TOKEN=') for v in x['Config'].get('Env',[]))}
def probe(host,headers=None):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request('http://127.0.0.1:8912/login/',headers={'Host':host,**(headers or {})}),timeout=5) as r:return r.status
    except urllib.error.HTTPError as exc:return exc.code

baseline=json.loads((ROOT/'config/migration-report.json').read_text())['table_counts']
with sqlite3.connect((ROOT/'data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
    changes={t:{'baseline':n,'current':db.execute('SELECT COUNT(*) FROM "'+t+'"').fetchone()[0]}
        for t,n in baseline.items() if db.execute('SELECT COUNT(*) FROM "'+t+'"').fetchone()[0]!=n}
    integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
public=json.loads((ROOT/'config/cloudflare-access.json').read_text())
token=PREP/'private/tunnel.token'
result={'checked_at':datetime.now(timezone.utc).isoformat(),'public_host':'cost.ban-butterfly.top',
    'tunnel_id':'188847e5-c1b3-4be1-a9e8-9894082e9a8a','public_dns_created_by_agent':False,'public_tunnel_route_created_by_agent':False,
    'public_gate_enabled':public['enabled'],'token_file':{'mode':oct(stat.S_IMODE(token.stat().st_mode)),
         'provisioned':token.stat().st_size>0,'is_symlink':token.is_symlink()},
    'rotation_user_confirmation_recorded':(PREP/'private/rotation-confirmed.json').is_file(),
    'containers':[inspect(n) for n in ['rongke-business-web-1','rongke-business-proxy-1','rongke-business-embedding-1','cost-cloudflared']],
    'origin_probes':{'cost_without_jwt':probe('cost.ban-butterfly.top'),'tailnet_login':probe('nanjia-nas.tail449d27.ts.net:8443'),
        'cloudflare_host_rewrite':probe('nanjia-nas.tail449d27.ts.net:8443',{'Cf-Connecting-IP':'203.0.113.8'})},
    'isolated_origin':json.loads((PREP/'acceptance-20261117/logs/cloudflare-isolation.json').read_text()),
    'database_integrity':integrity,'table_changes':changes,
    'business_counts_preserved':set(changes)<={'auth_user','core_auditevent','django_session'},
    'cloudflare_application':{'name':'cost','saved':True,'session_duration':'8h','http_only_cookie':True,
        'policy':'cost-Authorized-Users','policy_action':'Allow','include_type':'Emails','explicit_email_count':1,'everyone':False,
        'actual_browser_login_tested':False},
    'dns_conflicts':{'exact_cost_record_found':False,'zone_record_count':67,'workers_routes_configured':0,
        'root_www_devspace_preserved':True,'dns_or_mail_records_modified':False,'cache_rules_active':0,'cache_response_rules_active':0,'page_rules':0},
    'windows_regression_tests':61,'linux_candidate_tests':98,'external_and_cellular_acceptance_completed':False}
recovery=PREP/'reports/connector-recovery.json'
if recovery.is_file():result['connector_recovery']=json.loads(recovery.read_text())
(PREP/'reports/preparation-receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps({k:result[k] for k in ['public_gate_enabled','business_counts_preserved','database_integrity','token_file']}))
