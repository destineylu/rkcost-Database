"""Small local probes; filename deliberately avoids shadowing stdlib inspect."""
import sys,json,urllib.request,urllib.error,shutil
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from backend.operations.backup import atomic_json
STATE=ROOT/'runtime/registry/operations';STATE.mkdir(parents=True,exist_ok=True)
alerts=[]
class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('health_redirect_blocked')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),RejectRedirect())
result={'reachable':False,'healthy':False,'checked_at':datetime.now(timezone.utc).isoformat()}
try:
    with opener.open('http://127.0.0.1:8876/ops/health/',timeout=8) as response:
        body=json.loads(response.read(4096));result.update(reachable=True,healthy=body=={'service':'rongke-workbench','status':'ok'},http_status=response.status)
except urllib.error.HTTPError as e:result.update(reachable=True,http_status=e.code)
except Exception as e:result['error_type']=type(e).__name__
if not result['healthy']:alerts.append('service_unhealthy')
try:
    key=(ROOT/'runtime/local-models/service.key').read_text(encoding='ascii').strip()
    req=urllib.request.Request('http://127.0.0.1:8891/health',headers={'Authorization':'Bearer '+key})
    with opener.open(req,timeout=3) as response:result['embedding_healthy']=response.status==200
except Exception:result['embedding_healthy']=False
if not result['embedding_healthy']:alerts.append('local_embedding_unavailable')
config=STATE/'config.json';cfg=json.loads(config.read_text(encoding='utf-8-sig')) if config.exists() else {}
disks=[]
for path in [ROOT,Path(cfg.get('backup_store',ROOT))]:
    usage=shutil.disk_usage(path);disks.append({'drive':path.drive,'free_bytes':usage.free})
    if usage.free<5*1024**3:alerts.append('low_disk_space_'+path.drive)
backup=STATE/'last-backup.json';due=True
if backup.exists():
    data=json.loads(backup.read_text(encoding='utf-8'));age=(datetime.now(timezone.utc)-datetime.fromisoformat(data['completed_at'])).total_seconds()
    due=age>=24*3600
    if age>=36*3600:alerts.append('backup_over_36_hours_old')
else:alerts.append('no_successful_backup')
result.update(alerts=alerts,disks=disks,backup_due=due,paused=(STATE/'paused.flag').exists())
atomic_json(STATE/'status.json',result)
print(json.dumps(result))
