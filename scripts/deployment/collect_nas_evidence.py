"""Produce a credential-free deployment receipt on the NAS host."""
import json
import sqlite3
import subprocess
from datetime import datetime,timezone
from pathlib import Path
root=Path('/volume1/docker/rongke-workbench')
baseline=json.loads((root/'config/migration-report.json').read_text())
with sqlite3.connect((root/'data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
    counts={t:db.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0] for t in baseline['table_counts']}
    differences={t:{'source':n,'nas':counts[t]} for t,n in baseline['table_counts'].items() if counts[t]!=n}
    integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
    foreign=db.execute('PRAGMA foreign_key_check').fetchall()
    publications=[json.loads(r[0]) for r in db.execute('SELECT approved_scope FROM core_pricepublication')]
containers=[]
for name in ['rongke-business-web-1','rongke-business-proxy-1','rongke-business-embedding-1']:
    x=json.loads(subprocess.check_output(['docker','inspect',name]))[0]
    containers.append({'name':name,'image_id':x['Image'],'restart_policy':x['HostConfig']['RestartPolicy'],
        'state':x['State']['Status'],'health':x['State'].get('Health',{}).get('Status'),'restart_count':x['RestartCount'],
        'read_only_root':x['HostConfig']['ReadonlyRootfs'],'user':x['Config']['User'],
        'ports':x['HostConfig']['PortBindings'],'cap_drop':x['HostConfig']['CapDrop']})
result={'checked_at':datetime.now(timezone.utc).isoformat(),'code_base':'f90e321','nas_application_commit':'ac2ce47',
        'integrity':integrity,'foreign_key_errors':foreign,'table_counts':counts,'count_differences':differences,
        'all_business_counts_preserved':set(differences)<= {'auth_user','core_auditevent','django_session'},
        'published_prices':len(publications),'simulation_only_publications':sum(bool(p.get('simulation_only')) for p in publications),
        'transfer':json.loads((root/'reports/transfer-verification.json').read_text()),'containers':containers,
        'read_acceptance':json.loads((root/'logs/acceptance-read.json').read_text()),
        'write_acceptance':json.loads((root/'restore-drills/acceptance-final-20261117/logs/acceptance-write.json').read_text()),
        'ugos_docker_boot_service':subprocess.run(['systemctl','is-enabled','docker_serv'],capture_output=True,text=True).stdout.strip(),
        'whole_nas_reboot_tested':False,'external_ai_configured':False,'external_ai_user_choice':'leave unconfigured',
        'cad_native_preview':False,'windows_regression_tests':44,'linux_synthetic_business_tests':81}
(root/'reports/final-receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps({'all_business_counts_preserved':result['all_business_counts_preserved'],'integrity':integrity,
    'read_checks':len(result['read_acceptance']['checks']),'write_checks':len(result['write_acceptance']['checks'])}))
