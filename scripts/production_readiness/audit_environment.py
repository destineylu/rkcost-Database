"""Non-secret runtime, role and HTTP checks; reads the existing registry only."""
import os,sys,json,sqlite3,platform,importlib.metadata,urllib.request,urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/production-readiness'
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from backend.workbench.business_roles import ROLES
from backend.core.models import SourceGrant,AuditEvent
from backend.suppliers.models import SupplierAccess
users=[]
for user in get_user_model().objects.order_by('id'):
    permissions=sorted(user.get_all_permissions())
    users.append({'id':user.pk,'username':user.username,'active':user.is_active,'usable_password':user.has_usable_password(),'staff':user.is_staff,'superuser':user.is_superuser,'roles_with_all_required_permissions':[key for key,(_,codes) in ROLES.items() if codes and all(user.has_perm(code) for code in codes)],'explicit_permission_count':user.user_permissions.count(),'effective_permission_count':len(permissions),'source_grants':SourceGrant.objects.filter(user=user).count(),'supplier_access':list(SupplierAccess.objects.filter(user=user).values_list('supplier_id',flat=True))})
roles={key:{'label':label,'permissions':codes} for key,(label,codes) in ROLES.items()}
db=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').as_posix()+'?mode=ro',uri=True)
meta={'integrity':db.execute('pragma integrity_check').fetchone()[0],'foreign_key_violations':len(list(db.execute('pragma foreign_key_check'))),'journal_mode':db.execute('pragma journal_mode').fetchone()[0],'configured_timeout_seconds':settings.DATABASES['default']['OPTIONS']['timeout'],'sqlite_version':sqlite3.sqlite_version,'readiness_approval_counts':{t:db.execute('select count(*) from '+t).fetchone()[0] for t in ['suppliers_businessmasterdecision','suppliers_suppliercontract','core_pricepublication','core_workorder','core_settlementdraft','quotation_quotedraft','quotation_quoteline']}};db.close()
headers={}
for route in ['/login/','/','/business/master-data/','/framework/']:
    with urllib.request.urlopen('http://127.0.0.1:8876'+route,timeout=20) as response:headers[route]={'status':response.status,'final_path':response.url.split('8876',1)[-1],'headers':{k:response.headers.get(k) for k in ['Content-Security-Policy','X-Frame-Options','X-Content-Type-Options','Cache-Control','Referrer-Policy','Permissions-Policy']}}
log_info=[]
for p in (ROOT/'runtime/registry').glob('*.log'):
    data=p.read_bytes();log_info.append({'file':p.name,'bytes_read':len(data),'traceback_occurrences':data.count(b'Traceback (most recent call last)'),'http_500_lines':sum(b' 500 ' in line for line in data.splitlines()),'note':'历史日志累计计数，不推定为本轮新故障'})
result={'python':platform.python_version(),'django':django.get_version(),'executable':sys.executable,'database':meta,'runtime':{'debug':settings.DEBUG,'allowed_hosts':settings.ALLOWED_HOSTS,'loopback_only':True,'server':'Django runserver --noreload','workbench_lifecycle':settings.WORKBENCH_LIFECYCLE,'session_http_only':settings.SESSION_COOKIE_HTTPONLY,'session_samesite':settings.SESSION_COOKIE_SAMESITE,'session_secure':settings.SESSION_COOKIE_SECURE,'csrf_middleware':settings.MIDDLEWARE,'csrf_origin_null_scope':'Only loopback HTTP with valid cookie+token, foreign Origin denied','login_throttling':'10 attempts/loopback IP/locmem; single-process only','https':False},'roles':roles,'users':users,'http':headers,'audit_event_count':AuditEvent.objects.count(),'logs':log_info,'no_roles_or_approvals_modified':True}
from scripts.ingest_native_reorganized_excel import load_workbook
import openpyxl,xlrd,olefile
result['excel_runtime']={'openpyxl_version':openpyxl.__version__,'openpyxl_path':openpyxl.__file__,'xlrd_version':xlrd.__version__,'olefile_version':olefile.__version__,'note':'原读取器将base Python的site-packages加入路径；正式机迁移须锁定并验证全部依赖，不能仅复制venv或当前requirements。'}
(OUT/'environment-audit.json').write_text(json.dumps(result,ensure_ascii=False,default=str,indent=2),encoding='utf8')
print(json.dumps({'python':result['python'],'django':result['django'],'users':[{'username':u['username'],'superuser':u['superuser'],'active':u['active']} for u in users],'integrity':meta['integrity'],'foreign_key_violations':meta['foreign_key_violations'],'approval_counts':meta['readiness_approval_counts']},ensure_ascii=False))
