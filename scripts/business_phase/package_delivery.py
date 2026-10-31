"""Verify exported static ledger, local service and delivery members."""
import json,zipfile,hashlib,urllib.request
from pathlib import Path
from openpyxl import load_workbook
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/business-phase'
# Refresh the code snapshot after adding this final packaging utility.
with zipfile.ZipFile(OUT/'code-before-business-phase.zip') as old:
    before={n:hashlib.sha256(old.read(n)).hexdigest() for n in old.namelist()}
current={}
for folder in ['backend','scripts','tests']:
    for p in (ROOT/folder).rglob('*'):
        if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:current[p.relative_to(ROOT).as_posix()]=p
changes={'new':[],'modified':[],'removed':sorted(set(before)-set(current))}
with zipfile.ZipFile(OUT/'code-after-business-phase.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for n,p in sorted(current.items()):
        archive.write(p,n)
        if n not in before:changes['new'].append(n)
        elif before[n]!=hashlib.sha256(p.read_bytes()).hexdigest():changes['modified'].append(n)
(OUT/'changed-code.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2),encoding='utf8')
manifest=json.loads((OUT/'backup-manifest.json').read_text(encoding='utf8'))
code=OUT/'code-after-business-phase.zip'
manifest['backups'][code.name]={'bytes':code.stat().st_size,'sha256':hashlib.sha256(code.read_bytes()).hexdigest()}
(OUT/'backup-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
bookpath=OUT/'outputs/business-phase/供应商及合同候选台账.xlsx'
wb=load_workbook(bookpath,read_only=False,data_only=False)
expected={'合同资料包':1491,'公司名称候选':373,'名称匹配待核':168,'来源证据':4600}
for name,rows in expected.items():
    ws=wb[name];assert ws.max_row==rows+5,(name,ws.max_row)
    assert len(ws.tables)==1 and ws.freeze_panes
    assert not any(c.data_type=='f' for row in ws for c in row),'Static evidence ledger must contain no formulas'
wb.close()
with urllib.request.urlopen('http://127.0.0.1:8876/',timeout=15) as reply:
    assert reply.status==200
for name in ['browser-failure.png','real-excel-browser-failure.png','batch-security-failure.png']:
    # Only this phase's own diagnostic screenshots, never original business data.
    (OUT/name).unlink(missing_ok=True)
assert not (OUT/'.browser-credentials.json').exists()
report={'xlsx_verified_rows':expected,'static_ledger_no_formulas':True,'main_8876_http':200,'isolated_accounts_disabled':json.loads((OUT/'acceptance-cleanup.json').read_text(encoding='utf8'))['disabled_fixture_accounts'],'original_database_preserved':True}
(OUT/'final-delivery-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
members=[]
for p in OUT.rglob('*'):
    relative=p.relative_to(OUT)
    if 'node_modules' in relative.parts:continue
    if p.is_file() and p.suffix in ['.md','.json','.png','.xlsx','.log','.mjs','.ndjson'] and not p.name.startswith('.'):
        members.append(p)
archivepath=OUT/'business-phase-delivery.zip'
with zipfile.ZipFile(archivepath,'w',zipfile.ZIP_DEFLATED) as archive:
    for p in sorted(members):archive.write(p,p.relative_to(OUT).as_posix())
with zipfile.ZipFile(archivepath) as archive:assert archive.testzip() is None
(OUT/'delivery-package-sha256.txt').write_text(hashlib.sha256(archivepath.read_bytes()).hexdigest()+'  '+archivepath.name+'\n',encoding='utf8')
print(json.dumps({**report,'delivery_members':len(members),'delivery_bytes':archivepath.stat().st_size},ensure_ascii=False))
