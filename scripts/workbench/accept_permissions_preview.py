"""Seed synthetic personas and verify real HTTP on private 8899; no production writes."""
import hashlib
import html
import io
import json
import os
import re
import secrets
import sys
import uuid
import zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_permissions_preview'
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from backend.core.models import CaseCluster,SourceAsset,SourceOccurrence,NativeExcelSource,NativeExcelPriceCandidate,AuditEvent,PricePublication
from backend.core.document_models import DocumentAccessRule,DocumentUpload
from backend.workbench import document_access as access
OUT=ROOT/'tmp'/'permissions-preview'
assert Path(settings.DATABASES['default']['NAME']).resolve()==(OUT/'preview.sqlite3').resolve()
FIXTURE=OUT/'acceptance-accounts.json'

def seed():
    from PIL import Image,ImageDraw
    from openpyxl import Workbook
    if FIXTURE.exists():
        print('Synthetic acceptance accounts already exist; reuse without resetting passwords')
        return
    run=uuid.uuid4().hex[:6]
    password=secrets.token_urlsafe(24)
    users={}
    for role in ('admin','reader','restricted','downloader','uploader','reviewer','outsider'):
        user=get_user_model().objects.create_user('perm_'+run+'_'+role,password=password,
            is_staff=role=='admin',is_superuser=role=='admin')
        users[role]=user
    projects=[]
    sources=[]
    for index,label in enumerate(('A','B')):
        project=CaseCluster.objects.create(key='permission-acceptance-'+run+'-'+label,name='权限验收项目'+label+'（合成）',kind='project')
        projects.append(project)
        directory=Path(settings.WORKBENCH_ROOT)/'document-library'/('acceptance-'+run)/label
        directory.mkdir(parents=True,exist_ok=True)
        files=[]
        image=Image.new('RGB',(1000,1200),'white')
        draw=ImageDraw.Draw(image)
        draw.text((60,70),'SYNTHETIC PERMISSION ACCEPTANCE '+label+' '+run,fill='black')
        image.save(directory/('验收合同'+label+'.pdf'),'PDF')
        files.append(directory/('验收合同'+label+'.pdf'))
        image.save(directory/('验收图片'+label+'.png'))
        files.append(directory/('验收图片'+label+'.png'))
        wb=Workbook()
        ws=wb.active
        ws.title='合成价格'
        ws.append(['项目','名称','单位','数量','单价','合价'])
        ws.append([project.name,'验收专用清单'+label,'m2',2,10 if index==0 else 9999,20 if index==0 else 19998])
        wb.save(directory/('验收价格'+label+'.xlsx'))
        files.append(directory/('验收价格'+label+'.xlsx'))
        word=directory/('验收合同正文'+label+'.docx')
        with zipfile.ZipFile(word,'w') as archive:
            archive.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>合成合同'+label+' '+run+' 仅供权限验收，不代表业务金额。</w:t></w:r></w:p></w:body></w:document>')
        files.append(word)
        for path in files:
            data=path.read_bytes()
            sha=hashlib.sha256(data).hexdigest()
            asset,_=SourceAsset.objects.get_or_create(sha256=sha,defaults={'size_bytes':len(data),'extension':path.suffix})
            occurrence=SourceOccurrence.objects.create(asset=asset,cluster=project,registry_namespace='permission-acceptance-v1',registry_id=uuid.uuid4().hex,original_path=str(path))
            sources.append({'id':str(occurrence.pk),'project':label,'name':path.name,'path':str(path),'sha':sha})
            if path.suffix=='.xlsx':
                source=NativeExcelSource.objects.create(source_key=hashlib.sha256(str(path).encode()).hexdigest(),
                    relative_path=path.name,original_root=str(path.parent),source_sha256=sha,size_bytes=len(data),
                    document_stage_candidate='QUOTATION',project_group_candidate=project.name,business_directory='acceptance',
                    building_hint='A座',parser_version='SYNTHETIC',parsing_state='PARSED',findings={'synthetic':True})
                row=NativeExcelPriceCandidate.objects.create(source=source,worksheet='合成价格',source_row=2,table_header_row=1,
                    item_name='验收专用清单'+label,specification='合成样例',unit='m2',quantity_raw='2',unit_price_raw='10' if index==0 else '9999',
                    amount_raw='20' if index==0 else '19998',recomputed_amount='20' if index==0 else '19998',
                    amount_check='MONEY_MATCH',source_columns={'synthetic':True},price_stage_candidate='QUOTATION_UNCONFIRMED',row_fingerprint=sha)
                sources[-1]['price_id']=str(row.pk)
                sources[-1]['native_id']=str(source.pk)
    actions={'reader':['search','preview','copy'],'restricted':['search','preview'],'downloader':list(access.ACTIONS),
        'uploader':['search','preview','upload'],'reviewer':['search','preview','review_upload']}
    a_folder=next(Path(s['path']).parent for s in sources if s['project']=='A')
    for role,capabilities in actions.items():
        DocumentAccessRule.objects.create(user=users[role],folder=str(a_folder),actions=capabilities,effect='allow',
            reason='独立8899合成验收范围',created_by=users['admin'])
    codes=['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
    for role in ('reader','downloader'):
        users[role].user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
    record={'run':run,'password':password,'users':{k:{'id':v.pk,'username':v.username} for k,v in users.items()},
        'sources':sources,'folder':str(a_folder),'project_id':str(projects[0].pk)}
    FIXTURE.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Created seven synthetic personas and eight synthetic files only in private preview')

def verify():
    import urllib.request
    import urllib.parse
    import urllib.error
    import http.cookiejar
    from PIL import Image
    data=json.loads(FIXTURE.read_text(encoding='utf-8'))
    results=[]
    # Another private port can be accepted the same way (the database is always this worktree's copy).
    base=os.environ.get('PERMISSIONS_PREVIEW_URL','http://127.0.0.1:8899').rstrip('/')
    assert re.fullmatch(r'http://(127\.0\.0\.1|localhost):\d+',base),base
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,req,fp,code,msg,headers,newurl):
            return None
    def session(role=None):
        jar=http.cookiejar.CookieJar()
        opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),NoRedirect())
        if role:
            code,body,headers=req(opener,'/login/')
            token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',body.decode()).group(1)
            code,body,headers=req(opener,'/login/',{'username':data['users'][role]['username'],'password':data['password'],'csrfmiddlewaretoken':token})
            assert code==302,(role,code)
        return opener,jar
    def req(opener,path,values=None,raw=None,headers=None):
        body=urllib.parse.urlencode(values,doseq=True).encode() if values is not None else raw
        request=urllib.request.Request(base+path,data=body,headers=headers or {})
        try:
            with opener.open(request,timeout=30) as response:
                return response.status,response.read(),dict(response.headers)
        except urllib.error.HTTPError as response:
            return response.code,response.read(),dict(response.headers)
    def check(name,condition,**details):
        results.append({'name':name,'passed':bool(condition),**details})
        if not condition:
            raise AssertionError(name)
    def file_path(source,operation):
        return '/file-library/'+source['id']+'/'+operation+'/'
    a=next(s for s in data['sources'] if s['project']=='A' and s['name'].endswith('.pdf'))
    b=next(s for s in data['sources'] if s['project']=='B' and s['name'].endswith('.pdf'))
    anonymous,_=session()
    check('未登录无法读取资料',req(anonymous,file_path(a,'preview'))[0]==302)
    outsider,_=session('outsider')
    check('未授权账号无法预览',req(outsider,file_path(a,'preview'))[0]==403)
    reader,_=session('reader')
    status,body,_=req(reader,'/contract-search/')
    check('资料检索按项目隔离',status==200 and '验收合同A'.encode() in body and '验收合同B'.encode() not in body)
    check('只读人员不能下载原件',req(reader,file_path(a,'download'))[0]==403)
    status,body,_=req(reader,file_path(a,'preview'))
    check('只读人员可在线预览',status==200 and str(Path(a['path']).parent).encode() not in body)
    restricted,_=session('restricted')
    check('保密人员无法取得文字',req(restricted,file_path(a,'text'))[0]==403)
    check('保密人员无法取得原件',req(restricted,file_path(a,'download'))[0]==403)
    check('保密人员无法越权AI读取',req(restricted,'/assistant/')[0]==403)
    for item in [s for s in data['sources'] if s['project']=='A']:
        code,body,_=req(restricted,file_path(item,'preview'))
        check('保密预览格式 '+Path(item['name']).suffix,code==200,status=code)
        match=re.search(r'src="([^"]+/image/[^"]*)"',body.decode())
        image_path=html.unescape(match.group(1))
        code,png,headers=req(restricted,image_path)
        check('服务端水印图片 '+Path(item['name']).suffix,code==200 and png.startswith(b'\x89PNG') and hashlib.sha256(png).hexdigest()!=item['sha'])
        if item['name'].endswith('.pdf'):
            (OUT/'acceptance-watermarked-preview.png').write_bytes(png)
        with Image.open(io.BytesIO(png)) as image:
            check('预览图片可解码 '+Path(item['name']).suffix,image.width>0 and image.height>0)
    # Full-text passages: text needs the copy action; the AI tool needs ai and copy (backend/assistant/passages.py).
    from backend.assistant import passages,tools
    if passages.index_path().exists():
        phrase='仅供权限验收'
        own,other='合成合同A '+data['run'],'合成合同B '+data['run']
        query='/file-library/?q='+urllib.parse.quote(phrase)
        status,body,_=req(reader,query)
        text=body.decode()
        check('全文检索：普通查阅人员看到本项目正文',status==200 and '正文命中' in text and own in text and other not in text)
        status,body,_=req(restricted,query)
        check('全文检索：受限查阅人员看不到正文',status==200 and own not in body.decode() and other not in body.decode())
        status,body,_=req(outsider,query)
        check('全文检索：未授权账号没有任何命中',status==200 and own not in body.decode() and other not in body.decode())
        status,body,_=req(reader,'/contract-search/?q='+urllib.parse.quote(phrase))
        check('全文检索：普通账号旧检索入口同样按授权',status==200 and own in body.decode() and other not in body.decode())
        # A and B share the same wording after the phrase, so ask for project B's clause by name.
        b_query='/file-library/?q='+urllib.parse.quote('合成合同B '+data['run']+' '+phrase)
        status,body,_=req(reader,b_query)
        # The GET form echoes the user's search string. Inspect the results,
        # not the whole HTML response (which legitimately contains that input).
        result_section=body.decode().split('<section class="panel contract-folder-section">')[-1].split('</section>',1)[0]
        check('全文检索：点名检索其他项目条款也得不到',
              status==200 and 'class="contract-folder-entry"' not in result_section and other not in result_section)
        users=get_user_model().objects
        ai=lambda role:tools.run('search_documents',{'actor':users.get(pk=data['users'][role]['id']),'allowed_pdf':[],'records':set(),
            'files_read':set(),'files':None,'can_sql':False},{'q':phrase})['passages']
        found=ai('downloader')
        check('全文检索：AI 仅返回授权项目段落',any(own in p['text'] for p in found) and not any(other in p['text'] for p in found))
        check('全文检索：无AI授权的人员AI得不到段落',ai('reader')==[])
    downloader,_=session('downloader')
    code,body,_=req(downloader,file_path(a,'download'))
    check('下载人员获得哈希匹配原件',code==200 and hashlib.sha256(body).hexdigest()==a['sha'])
    check('下载授权不能跨项目',req(downloader,file_path(b,'download'))[0]==403)
    excel=next(s for s in data['sources'] if s.get('price_id') and s['project']=='A')
    other_excel=next(s for s in data['sources'] if s.get('price_id') and s['project']=='B')
    code,body,_=req(reader,'/prices/unified/NATIVE/'+excel['price_id']+'/original/')
    check('旧Excel原件URL不能绕过下载',code==403)
    check('修改价格记录ID不能越界',req(reader,'/prices/unified/NATIVE/'+other_excel['price_id']+'/sheet/')[0]==403)
    code,body,_=req(downloader,'/prices/unified/?q='+urllib.parse.quote('验收专用清单')+'&export=xlsx')
    from openpyxl import load_workbook
    rows=str(list(load_workbook(io.BytesIO(body)).active.values)) if code==200 else ''
    check('Excel导出不含其他项目',code==200 and '验收专用清单A' in rows and '验收专用清单B' not in rows)
    uploader,jar=session('uploader')
    code,body,_=req(uploader,'/data/upload/')
    token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',body.decode()).group(1)
    sample=io.BytesIO()
    Image.new('RGB',(70,90),tuple(secrets.randbelow(256) for _ in range(3))).save(sample,format='PNG')
    boundary='PERMISSION'+uuid.uuid4().hex
    def multipart(folder):
        parts=[]
        for key,value in {'csrfmiddlewaretoken':token,'folder':folder}.items():
            parts.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+'"\r\n\r\n'+value+'\r\n').encode())
        parts.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="accept-upload-'+uuid.uuid4().hex[:6]+'.png"\r\nContent-Type: image/png\r\n\r\n').encode()+sample.getvalue()+b'\r\n')
        parts.append(('--'+boundary+'--\r\n').encode())
        return b''.join(parts)
    headers={'Content-Type':'multipart/form-data; boundary='+boundary,'Referer':base+'/data/upload/'}
    code,body,_=req(uploader,'/data/upload/',raw=multipart(str(Path(b['path']).parent)),headers=headers)
    check('上传人员无法写其他目录',code==403)
    before=SourceOccurrence.objects.count()
    code,body,_=req(uploader,'/data/upload/',raw=multipart(data['folder']),headers=headers)
    check('获授权上传进入待审核区',code==302 and SourceOccurrence.objects.count()==before)
    item=DocumentUpload.objects.filter(owner_id=data['users']['uploader']['id'],status='pending').latest('created_at')
    reviewer,_=session('reviewer')
    code,body,_=req(reviewer,'/data/document-uploads/'+str(item.pk)+'/preview/')
    check('审核人员可安全预览暂存文件',code==200)
    code,body,_=req(reviewer,'/data/document-uploads/')
    csrf=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',body.decode()).group(1)
    code,body,_=req(reviewer,'/data/document-uploads/',{'csrfmiddlewaretoken':csrf,'action':'review','upload_id':item.pk,'decision':'approve','note':'合成验收：资料格式和来源已核对'})
    item.refresh_from_db()
    check('独立审核后登记为文件资料',code==302 and item.status=='approved' and item.occurrence_id is not None)
    check('上传审核不自动发布价格',not PricePublication.objects.filter(price__primary_evidence__occurrence_id=item.occurrence_id).exists())
    admin,_=session('admin')
    code,body,_=req(admin,'/system/users/')
    check('管理员图形权限中心可用',code==200 and '批量授权与禁止例外'.encode() in body and '最终有效权限'.encode() in body)
    if passages.index_path().exists():
        status,page,_=req(admin,'/contract-search/?q='+urllib.parse.quote('合成合同B '+data['run']+' '+phrase))
        # Some templates use a section tag rather than div: fall back to the
        # hit list fragment, never to the echoed search input.
        hits_start=page.decode().find('<div class="contract-folder-list">')
        result_area=page.decode()[hits_start:] if hits_start >= 0 else ''
        check('全文检索：管理员可检索全部项目正文',
              status==200 and hits_start >= 0 and other in result_area)
    csrf=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',body.decode()).group(1)
    code,preview,_=req(reader,file_path(a,'preview'))
    old_image=html.unescape(re.search(r'src="([^"]+/image/[^"]*)"',preview.decode()).group(1))
    rule=DocumentAccessRule.objects.create(user_id=data['users']['reader']['id'],occurrence_id=a['id'],actions=['preview'],effect='deny',reason='HTTP验收临时拒绝',created_by_id=data['users']['admin']['id'])
    check('权限撤销立即影响旧预览凭证',req(reader,old_image)[0]==403)
    code,body,_=req(admin,'/system/document-permissions/',{'csrfmiddlewaretoken':csrf,'action':'revoke','rules':[str(rule.pk)]})
    check('管理员批量撤销可用',code==302)
    check('规则变更后旧预览凭证持续失效',req(reader,old_image)[0]==403)
    check('重新打开后按最新授权预览',req(reader,file_path(a,'preview'))[0]==200)
    check('权限变更和文件访问留有审计',AuditEvent.objects.filter(operation='document.rule_revoke',actor_id=data['users']['admin']['id']).exists() and AuditEvent.objects.filter(operation='document.preview_image').exists())
    (OUT/'http-acceptance.json').write_text(json.dumps({'checks':results,'passed':all(r['passed'] for r in results)},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'http_checks':len(results),'passed':all(r['passed'] for r in results)},ensure_ascii=False))

if '--seed' in sys.argv:
    seed()
if '--http' in sys.argv:
    verify()
