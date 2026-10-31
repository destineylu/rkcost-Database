"""Read-only real-data checks, including independent XML replay of 660 cells."""
import hashlib
import json
import os
from pathlib import Path
import posixpath
import sqlite3
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts/workbench'));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from backend.core import models
from backend.ingestion.storage import LocalStorage,digest_stream
from backend.pricing.mapping import build_mapping
from backend.pricing.package import load_package
from backend.pricing.access import visible_candidates
from fingerprints import domain_fingerprints,original_fingerprints
checks=[]
def check(name,passed):
    assert passed,name
    checks.append(name)
def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
baseline=read('docs/pricing/real-baseline.json')
check('13 business tables unchanged',domain_fingerprints()==baseline['domain'])
check('27 originals unchanged',original_fingerprints(ROOT)==baseline['originals'])
store=LocalStorage(settings.WORKBENCH_ROOT/'evidence')
sources={s.registry_id:s for s in models.SourceOccurrence.objects.select_related('asset')}
for sid,source in sources.items():
    with store.open_verified(source.asset.storage_key,source.asset.sha256,source.asset.size_bytes) as stream:sha,size=digest_stream(stream)
    check('controlled copy '+sid,(sha,size)==(source.asset.sha256,source.asset.size_bytes))
frozen=read('docs/catalog/pilot-verification.json')['frozen_input_sha256']
for path,sha in frozen.items():check('frozen input '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
package=load_package(settings.WORKBENCH_ROOT/'price-candidates')
expected=build_mapping(read('eval/candidates/price-records.json'),read('data/parsers/native-row-evidence.json'),read('docs/parsers/numeric-token-differences.json'),read('data/gold/framework-086/supplement-03/row-review.json'),frozen)
check('deterministic package replay',package==expected)
rows=package['records'];native=[r for r in rows if r['text_kind']=='original_saved_excel_cells'];scan=[r for r in rows if r['text_kind']=='visual_summary_not_verbatim']
check('345 unique candidates',len(rows)==345 and len({r['id'] for r in rows})==345)
check('110 native and 235 scan',len(native)==110 and len(scan)==235)
check('7 unknown prices unchanged',[r['id'] for r in rows if r['unit_price_candidate'] is None]==read('eval/candidates/build-manifest.json')['unknown_price_fields'])
check('35 exact token differences and 26 rows',sum(r['numeric_difference_count'] for r in rows)==35 and sum(bool(r['numeric_difference_count']) for r in rows)==26)
check('35 precision issues retained',sum(r['precision_issue_count'] for r in rows)==35)
check('scan field gaps explicit',sum(f['status']=='scan_field_evidence_missing' and f['evidence_id'] is None and f['source_text'] is None for r in scan for f in r['fields'])==1410)
check('only 17 existing OCR auxiliaries',sum(bool(r['ocr_evidence_id']) for r in rows)==17)
# Independent ZIP/XML reader: no production parser, float, openpyxl or rounding.
S='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
xml_cells={}
for sid in sorted({r['source_id'] for r in native}):
    source=sources[sid]
    with store.open_verified(source.asset.storage_key,source.asset.sha256,source.asset.size_bytes) as stream,zipfile.ZipFile(stream) as book:
        rels={r.attrib['Id']:r.attrib['Target'] for r in ET.fromstring(book.read('xl/_rels/workbook.xml.rels'))}
        shared=[]
        if 'xl/sharedStrings.xml' in book.namelist():shared=[''.join(t.text or '' for t in si.iter(S+'t')) for si in ET.fromstring(book.read('xl/sharedStrings.xml'))]
        workbook=ET.fromstring(book.read('xl/workbook.xml'))
        for sheet in workbook.find(S+'sheets'):
            target=rels[sheet.attrib[R+'id']];path=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl',target))
            cells={}
            for cell in ET.fromstring(book.read(path)).iter(S+'c'):
                v=cell.find(S+'v');value=None if v is None else (v.text or '')
                if cell.attrib.get('t')=='s' and value is not None:value=shared[int(value)]
                elif cell.attrib.get('t')=='inlineStr':value=''.join(t.text or '' for t in cell.iter(S+'t'))
                cells[cell.attrib['r']]=value
            xml_cells[(sid,sheet.attrib['name'])]=cells
for row in native:
    for field in row['fields']:
        loc=field['locator'];actual=xml_cells[(row['source_id'],loc['worksheet'])].get(loc['cell_range'])
        check('independent XML '+row['id']+'/'+field['key'],actual==field['source_text'])
import pypdfium2
for sid in {r['source_id'] for r in scan}:
    source=sources[sid]
    with store.open_verified(source.asset.storage_key,source.asset.sha256,source.asset.size_bytes) as stream:
        pdf=pypdfium2.PdfDocument(stream);pages=len(pdf);pdf.close()
    for row in [r for r in scan if r['source_id']==sid]:check('original page exists '+row['id'],1<=row['row_locator']['page']<=pages)
user=User.objects.get(username='RK')
check('RK remains read-only',user.is_active and not user.is_superuser and not user.is_staff and not user.groups.exists() and not user.user_permissions.exists())
check('RK view grants only',models.SourceGrant.objects.filter(user=user,revoked_at__isnull=True).count()==27 and not models.SourceGrant.objects.filter(user=user,can_review=True).exists() and models.SourceGrant.objects.exclude(user=user).count()==0)
check('RK can read all 345',len(visible_candidates(user))==345)
check('no real prices reviews or publications',all(getattr(models,n).objects.count()==0 for n in ['PriceLine','PriceRevision','ReviewDecision','PricePublication']))
check('association and authority unconfirmed',not models.ContractVersion.objects.filter(authority_state='confirmed').exists() and not models.DocumentLinkRevision.objects.filter(next_revision__isnull=True,state='confirmed').exists())
client=Client(HTTP_HOST='127.0.0.1');client.force_login(user)
for query,count in [('',345),('?kind=native',110),('?kind=scan',235),('?issue=unknown',7),('?issue=tokens',26)]:
    response=client.get('/price-candidates/'+query);check('HTTP list '+query,response.status_code==200 and f'{count} 条结果' in response.content.decode())
for cid in ['F2141-BOQ-r15','F3529-3.84','F2219-BOQ-r35']:
    response=client.get('/price-candidates/'+cid+'/');html=response.content.decode()
    check('HTTP real detail '+cid,response.status_code==200 and '未批准候选' in html and 'F:\\' not in html and 'F:/' not in html)
    check('HTTP read-only '+cid,'不能编辑、确认字段或批准价格' in html)
    if cid=='F2141-BOQ-r15':check('raw and prior token distinct','134.63999999999999' in html and '134.64' in html)
    else:check('unknown not zero '+cid,'未知' in html)
for mode,port in [('registry',8765),('demo',8767)]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/login/',timeout=15) as response:check('live loopback '+mode,response.status==200 and 'no-store' in response.headers['Cache-Control'])
check('demo does not inherit real package',not (ROOT/'runtime/workbench-demo/price-candidates/active.json').exists())
demo=sqlite3.connect('file:'+str(ROOT/'runtime/workbench-demo/demo.sqlite3').replace('\\','/')+'?mode=ro',uri=True)
check('demo remains synthetic',demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==12 and demo.execute('SELECT count(*) FROM core_pricepublication').fetchone()[0]==0);demo.close()
check('business unchanged after reading',domain_fingerprints()==baseline['domain'])
report={'task':'T10-B1','checks_passed':len(checks),'checks':checks,'rows':345,'independent_xml_fields':660,'scan_original_pages_checked':235,
    'unknown_prices':7,'token_difference_fields':35,'token_difference_rows':26,'scan_field_gaps':1410,'ocr_auxiliary_rows':17,
    'real_business_rows_unchanged':True,'originals_controlled_copies_frozen_inputs_unchanged':True,'real_price_lines':0,'real_price_revisions':0,'real_price_publications':0,
    'PostgreSQL_executed':False,'business_approval':False}
(ROOT/'docs/pricing/data-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'}))
