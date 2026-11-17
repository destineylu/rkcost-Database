"""Real data read acceptance; write tests are restricted to a disposable restore."""
import os
import sys
import io
import json
import hashlib
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_nas_business')
import django
django.setup()
from django.conf import settings
from django.test import Client
from django.urls import reverse
from django.contrib.auth import get_user_model
from backend.core.models import SourceOccurrence, PricePublication
from backend.workbench.document_views import source

report = {'checks':[], 'failures':[]}
def check(name,passed,**details):
    item={'name':name,'passed':bool(passed),**details}
    report['checks'].append(item)
    if not passed:report['failures'].append(item)
    print(json.dumps(item,ensure_ascii=False),flush=True)

client=Client(HTTP_HOST='192.168.8.159:8911')
admin=get_user_model().objects.get(username='nas-admin')
client.force_login(admin)
def get(url,who=client):
    return who.get(url,secure=True)
modules=['home','assistant','quotations','framework_hub','supplier_dashboard','contract_search','integration_settings']
for name in modules+['cost_analytics','framework_summary','framework_agreements','document_uploads','document_manage']:
    try:
        started=time.monotonic()
        r=get(reverse('workbench:'+name))
        check(name,r.status_code==200,status=r.status_code,seconds=round(time.monotonic()-started,3))
    except Exception as exc:check(name,False,error=type(exc).__name__+': '+str(exc)[:250])
for q in ['RK-F-GC-2026-086','吊顶','质保金']:
    try:
        r=get('/contract-search/',who=client) if not q else client.get('/contract-search/',{'q':q},secure=True)
        check('contract/fulltext search '+q,r.status_code==200,status=r.status_code,bytes=len(r.content))
    except Exception as exc:check('search '+q,False,error=str(exc)[:250])
r=client.get('/prices/unified/',{'q':'吊顶'},secure=True)
check('real price search',r.status_code==200,status=r.status_code)
samples={}
for ext in ['.xlsx','.xls','.pdf','.docx','.doc','.dwg']:
    found=False
    candidates=SourceOccurrence.objects.select_related('asset').filter(asset__extension=ext,asset__size_bytes__gt=1024).order_by('asset__size_bytes')[:20]
    errors=[]
    for occurrence in candidates:
        try:
            path=source(occurrence)
            if path.name.startswith('~'):continue
            download=get(reverse('workbench:document_download',args=[occurrence.pk]))
            data=b''.join(download.streaming_content) if download.streaming else download.content
            good=download.status_code==200 and hashlib.sha256(data).hexdigest()==occurrence.asset.sha256
            if not good:raise ValueError('download/hash mismatch')
            if ext!='.dwg':
                preview=get(reverse('workbench:document_preview',args=[occurrence.pk]))
                if preview.status_code!=200:raise ValueError('preview status '+str(preview.status_code))
                import re,html
                token=re.search(r'token=([^"&]+)',preview.content.decode())
                if not token:raise ValueError('preview token missing')
                image=get(reverse('workbench:document_image',args=[occurrence.pk])+'?token='+html.unescape(token[1]))
                png=b''.join(image.streaming_content) if image.streaming else image.content
                if image.status_code!=200 or not png.startswith(b'\x89PNG'):raise ValueError('preview image failed')
            check('original '+ext,True,occurrence=str(occurrence.pk),download_bytes=len(data),sha256=occurrence.asset.sha256,preview=ext!='.dwg')
            samples[ext]=str(occurrence.pk)
            found=True
            break
        except Exception as exc:errors.append(str(exc)[:150])
    if not found:check('original '+ext,False,errors=errors)

anonymous=Client(HTTP_HOST='192.168.8.159:8911')
for route in ['/','/framework/','/suppliers/','/file-library/']:
    r=get(route,anonymous)
    check('anonymous denied '+route,r.status_code in (302,403),status=r.status_code)
for ext,pk in samples.items():
    r=get(reverse('workbench:document_download',args=[pk]),anonymous)
    check('anonymous download denied '+ext,r.status_code in (302,403),status=r.status_code)
bad=Client(HTTP_HOST='attacker.invalid').get('/login/',secure=True)
check('host denied',bad.status_code==400,status=bad.status_code)
csrf=Client(enforce_csrf_checks=True,HTTP_HOST='192.168.8.159:8911')
csrf.force_login(admin)
r=csrf.post('/quotations/',{'name':'must not be created'},secure=True,HTTP_ORIGIN='https://attacker.invalid')
check('cross-origin mutation denied',r.status_code==403,status=r.status_code)

try:
    from backend.analysis.semantic import embed,scores
    vectors=embed(['办公区域吊顶维修','卫生间管道更换'])
    check('NAS BGE inference',len(vectors)==2 and all(len(v)==512 for v in vectors),dimensions=[len(v) for v in vectors])
    values=scores(admin,['吊顶拆除与安装','卫生间给水管更换'],'吊顶维修')
    check('semantic ranking',len(values)==2 and values[0]>values[1],scores=values)
except Exception as exc:check('NAS BGE inference',False,error=str(exc)[:200])
try:
    from backend.assistant import passages
    from backend.workbench.document_views import content_hits
    from backend.workbench.document_access import Policy
    stats=passages.stats()
    hits=content_hits(admin,Policy(admin),'质保金')
    check('existing fulltext index',stats['passages']>0 and hits['matched']>0,stats=stats,matched=hits['matched'])
except Exception as exc:check('existing fulltext index',False,error=str(exc)[:250])

if '--write' in sys.argv:
    assert Path('/data/database/ACCEPTANCE_COPY').is_file(),'Write acceptance only on disposable restore'
    from backend.quotation.models import QuoteDraft
    r=client.post('/quotations/',{'name':'NAS验收-隔离合成报价','building':'测试','floor':'1','notes':'隔离恢复副本，仅测试，不作真实审批'},secure=True)
    quote=QuoteDraft.objects.filter(owner=admin,name='NAS验收-隔离合成报价').latest('created_at')
    check('create isolated quotation',r.status_code==302,status=r.status_code)
    from backend.quotation.services import manual_add
    manual_add(admin,quote.pk,str(quote.version),name='合成验收子目',specification='测试',unit='项',unit_price='12.50',quantity='2',discipline='other')
    r=get(reverse('workbench:quote_export',args=[quote.pk]))
    import openpyxl
    book=openpyxl.load_workbook(io.BytesIO(r.content),data_only=True)
    check('Excel quotation export',r.status_code==200 and len(book.sheetnames)>0,sheets=book.sheetnames,bytes=len(r.content))
    book.close()
    outsider=get_user_model().objects.create_user('nas-acceptance-outsider')
    restricted=Client(HTTP_HOST='192.168.8.159:8911');restricted.force_login(outsider)
    for name in ['document_manage','integration_settings','supplier_dashboard','framework_hub']:
        r=get(reverse('workbench:'+name),restricted)
        check('ungranted role denied '+name,r.status_code==403,status=r.status_code)
    for ext,pk in samples.items():
        r=get(reverse('workbench:document_download',args=[pk]),restricted)
        check('ungranted download denied '+ext,r.status_code==403,status=r.status_code)
    from backend.core.document_models import DocumentAccessRule
    occurrence=SourceOccurrence.objects.get(pk=samples['.pdf'])
    rule=DocumentAccessRule.objects.create(user=outsider,occurrence=occurrence,actions=['search','preview'],effect='allow',reason='disposable acceptance',created_by=admin)
    r=get(reverse('workbench:document_preview',args=[occurrence.pk]),restricted)
    check('preview-only role can preview',r.status_code==200,status=r.status_code)
    r=get(reverse('workbench:document_download',args=[occurrence.pk]),restricted)
    check('preview grant does not grant download',r.status_code==403,status=r.status_code)
    from django.core.files.uploadedfile import SimpleUploadedFile
    from backend.core.document_models import DocumentUpload
    book=openpyxl.Workbook();book.active.append(['NAS隔离上传验收','仅测试']);content=io.BytesIO();book.save(content);book.close()
    r=client.post('/data/document-uploads/',{'file':SimpleUploadedFile('nas-acceptance.xlsx',content.getvalue()),'folder':'/originals'},secure=True)
    upload=DocumentUpload.objects.filter(owner=admin,filename='nas-acceptance.xlsx').first()
    check('isolated upload remains pending',r.status_code==302 and upload is not None and upload.status=='pending' and upload.occurrence_id is None,status=r.status_code)

report['published_price_count']=PricePublication.objects.count()
report['all_passed']=not report['failures']
Path('/logs/acceptance-write.json' if '--write' in sys.argv else '/logs/acceptance-read.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print('ACCEPTANCE_RESULT',report['all_passed'],len(report['checks']),flush=True)
sys.exit(0 if report['all_passed'] else 1)
