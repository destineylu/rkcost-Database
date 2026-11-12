"""Read-only rendering of a small original-file sample. No OCR or full-corpus pass."""
import json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_permissions_preview'
import django
django.setup()
from backend.core.models import SourceOccurrence
from backend.workbench.document_views import source
from backend.workbench.document_render import render_image
OUT=ROOT/'tmp'/'permissions-preview'
results=[]
for extension in ('.pdf','.docx','.xlsx','.xls','.jpg','.png'):
    tried=0
    found=False
    candidates=SourceOccurrence.objects.select_related('asset').filter(asset__extension=extension).exclude(registry_namespace__in=('permission-acceptance-v1','document-upload-v1'))
    for occurrence in candidates.iterator():
        try:
            path=source(occurrence)
        except Exception:
            continue
        tried+=1
        try:
            image,total=render_image(path,1,'权限升级 · 只读抽样验收')
            image.close()
            results.append({'extension':extension,'rendered':True,'pages':total,'occurrence_id':str(occurrence.pk),'sha256':occurrence.asset.sha256})
            found=True
            break
        except Exception:
            if tried>=3:
                break
    if not found:
        results.append({'extension':extension,'rendered':False,'attempted':tried,'note':'没有可安全预览的抽样文件；失败关闭，不返回原件'})
(OUT/'original-sample-check.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False))
