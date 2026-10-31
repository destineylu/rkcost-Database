"""Read-only render of signed-scan identity pages; no OCR or authority inference."""
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from backend.core.models import SourceOccurrence
from backend.ingestion.storage import LocalStorage
from backend.ingestion.ocr_adapter import DerivedStore,render_page
occ=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id='F2047')
source=LocalStorage(ROOT/'runtime/registry/evidence');images=DerivedStore(ROOT/'runtime/registry/ocr-images')
pages=[]
for number in [1,2,3]:
    with source.open_verified(occ.asset.storage_key,occ.asset.sha256,occ.asset.size_bytes) as stream:
        image=render_page(stream,number,images)
    pages.append({'source_id':'F2047','source_sha256':occ.asset.sha256,'image':image})
    print(str(images.open(image)))
(ROOT/'data/catalog/rendered-identity-pages.json').write_text(json.dumps(pages,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
